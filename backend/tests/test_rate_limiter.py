"""Tests for Part 2: non-blocking routes, shared rate limiter, Propose errors, and Vibe 429."""

from __future__ import annotations

import asyncio
import inspect
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import app.main as main_mod
from app.auth.dependencies import authenticate
from app.auth.sessions import CurrentUser
from app.core.exceptions import MISTRAL_BUSY_MESSAGE, MistralAPIError, MistralRateLimitError
from app.integrations.mistral import rate_limiter as rl
from app.integrations.mistral.agents_runtime import AgentTurnResult
from app.services.autofix import codestral_service, fix_agent_service
from app.services.autofix.verification import engine, vibe_runner


class _FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class _Http429(Exception):
    def __init__(self, retry_after: str | None = None) -> None:
        self.status_code = 429
        self.response = SimpleNamespace(
            status_code=429,
            headers={"retry-after": retry_after} if retry_after is not None else {},
        )
        super().__init__("Too Many Requests")


def test_only_health_route_is_async_def():
    routes_dir = Path(__file__).resolve().parents[1] / "app" / "api" / "v1" / "routes"
    async_handlers = []
    for path in sorted(routes_dir.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        for line in text.splitlines():
            if line.startswith("async def "):
                async_handlers.append((path.name, line.strip()))
    assert async_handlers == [("health.py", "async def health() -> dict:")]


def test_rate_limiter_retries_429_and_honors_retry_after():
    clock = _FakeClock()
    limiter = rl.RateLimiter(max_concurrency=5, max_retries=3, max_wait_s=30.0, clock=clock, sleep=clock.sleep)
    attempts = 0

    def flaky() -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise _Http429(retry_after="2")
        if attempts == 2:
            raise _Http429(retry_after=None)
        return "ok"

    assert limiter.call(flaky, origin="test") == "ok"
    assert attempts == 3
    assert clock.sleeps == [2.0, 1.0]


def test_rate_limiter_raises_busy_after_max_retries():
    clock = _FakeClock()
    limiter = rl.RateLimiter(max_concurrency=5, max_retries=2, max_wait_s=30.0, clock=clock, sleep=clock.sleep)
    calls = 0

    def always_429() -> None:
        nonlocal calls
        calls += 1
        raise _Http429(retry_after="1")

    with pytest.raises(MistralRateLimitError) as exc_info:
        limiter.call(always_429, origin="test")
    assert exc_info.value.message == MISTRAL_BUSY_MESSAGE
    assert exc_info.value.retry_after_s == 1
    assert calls == 3


def test_rate_limiter_stops_when_wait_exceeds_max_wait():
    clock = _FakeClock()
    limiter = rl.RateLimiter(max_concurrency=5, max_retries=3, max_wait_s=5.0, clock=clock, sleep=clock.sleep)

    def long_retry() -> None:
        raise _Http429(retry_after="12")

    with pytest.raises(MistralRateLimitError) as exc_info:
        limiter.call(long_retry, origin="test")
    assert exc_info.value.message == MISTRAL_BUSY_MESSAGE
    assert clock.sleeps == []


def test_rate_limiter_enforces_max_concurrency_of_5():
    limiter = rl.RateLimiter(max_concurrency=5, max_retries=0, max_wait_s=10.0)
    entered = 0
    lock = threading.Lock()
    barrier = threading.Event()

    def slow_call(idx: int) -> int:
        nonlocal entered
        with lock:
            entered += 1
            if entered == 5:
                barrier.set()
        barrier.wait(timeout=2.0)
        time.sleep(0.05)
        return idx

    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(lambda i: limiter.call(slow_call, i, origin="test"), range(12)))

    assert sorted(results) == list(range(12))
    assert limiter.peak_active == 5


def test_rate_limited_http_transport_retries_and_raises_busy():
    clock = _FakeClock()
    limiter = rl.RateLimiter(max_concurrency=5, max_retries=2, max_wait_s=30.0, clock=clock, sleep=clock.sleep)
    responses = [
        SimpleNamespace(status_code=429, headers={"retry-after": "1"}, closed=False, close=lambda: None),
        SimpleNamespace(status_code=200, headers={}, closed=False, close=lambda: None),
    ]
    seen = 0

    class _Inner:
        def handle_request(self, _req):
            nonlocal seen
            resp = responses[seen]
            seen += 1
            return resp

        def close(self) -> None:
            pass

    transport = rl.RateLimitedSyncTransport(_Inner(), limiter)
    resp = transport.handle_request(SimpleNamespace(url="https://api.mistral.ai/v1/models"))
    assert resp.status_code == 200
    assert seen == 2
    assert clock.sleeps == [1.0]


def test_call_async_retries_rate_limited_agent_result():
    clock = _FakeClock()
    limiter = rl.RateLimiter(max_concurrency=5, max_retries=2, max_wait_s=30.0, base_delay_s=0.0, clock=clock, sleep=clock.sleep)
    calls = 0

    async def fake_turn() -> AgentTurnResult:
        nonlocal calls
        calls += 1
        if calls == 1:
            return AgentTurnResult(status="failed", error_code="completion_rate_limited", error="429")
        return AgentTurnResult(status="completed", text="{}")

    res = asyncio.run(
        limiter.call_async(
            fake_turn,
            origin="test_agent",
            is_rate_limited_result=lambda r: r.status == "failed" and r.error_code == "completion_rate_limited",
        )
    )
    assert res.status == "completed"
    assert calls == 2


def test_slow_sync_route_does_not_block_health(monkeypatch):
    from app.api.v1.routes import filters as filters_route

    admin = CurrentUser(id="test", email="user 1", name="Test", role="admin", permissions=frozenset())
    monkeypatch.setitem(main_mod.app.dependency_overrides, authenticate, lambda: admin)
    started = threading.Event()
    release = threading.Event()

    def slow_traces():
        started.set()
        release.wait(timeout=3.0)
        return []

    monkeypatch.setattr(filters_route, "get_raw_traces", slow_traces)
    client = TestClient(main_mod.app)
    with ThreadPoolExecutor(max_workers=2) as pool:
        slow_future = pool.submit(client.get, "/api/filters")
        assert started.wait(timeout=2.0)
        t0 = time.monotonic()
        health_resp = client.get("/api/health")
        elapsed = time.monotonic() - t0
        release.set()
        slow_resp = slow_future.result(timeout=3.0)

    assert health_resp.status_code == 200
    assert slow_resp.status_code == 200
    assert elapsed < 0.5


def test_route_returns_429_with_busy_message_and_retry_after(monkeypatch):
    from app.api.v1.routes import filters as filters_route

    admin = CurrentUser(id="test", email="user 1", name="Test", role="admin", permissions=frozenset())
    monkeypatch.setitem(main_mod.app.dependency_overrides, authenticate, lambda: admin)

    def busy():
        raise MistralRateLimitError(MISTRAL_BUSY_MESSAGE, origin="test", retry_after_s=7)

    monkeypatch.setattr(filters_route, "get_raw_traces", busy)
    client = TestClient(main_mod.app)
    resp = client.get("/api/filters")

    assert resp.status_code == 429
    assert resp.json() == {"detail": MISTRAL_BUSY_MESSAGE}
    assert resp.headers.get("retry-after") == "7"


def test_propose_propagates_api_and_rate_limit_errors(monkeypatch, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "mod.py").write_text("def broken(x):\n    return x\n", encoding="utf-8")

    monkeypatch.setattr(fix_agent_service, "LOCAL_REPO_PATH", str(repo))
    monkeypatch.setattr(
        "app.services.autofix.verification.replay.build_replay_bundle",
        lambda *_a, **_kw: {"exception": {"frames": []}},
    )
    monkeypatch.setattr(
        "app.services.autofix.local_code_reader.find_file",
        lambda **_kw: ("mod.py", {"function_name": "broken", "module_path": "mod"}),
    )

    def raise_busy(**_kw):
        raise MistralRateLimitError(MISTRAL_BUSY_MESSAGE, origin="test", retry_after_s=4)

    monkeypatch.setattr(fix_agent_service, "diagnose_code_fix", raise_busy)
    with pytest.raises(MistralRateLimitError):
        fix_agent_service.propose_fix("trace-1", "broken", "OTHER", [])

    def fail_turn(**_kw):
        return AgentTurnResult(status="failed", error_code="completion_unavailable", error="503 down")

    monkeypatch.setattr(codestral_service, "run_agent_turn", fail_turn)
    with pytest.raises(MistralAPIError):
        codestral_service.MistralRemediationAgent().diagnose_and_recommend("broken", "OTHER", [], {})


def test_vibe_runner_detects_rate_limit_in_vibe_log(tmp_path, monkeypatch):
    vibe_home = tmp_path / "vibe_home"
    logs_dir = vibe_home / "logs"
    logs_dir.mkdir(parents=True)
    log_file = logs_dir / "vibe.log"
    log_file.write_text("INFO old run completed\n", encoding="utf-8")

    monkeypatch.setattr(vibe_runner, "find_vibe_command", lambda: ["fake-vibe"])
    monkeypatch.setattr("app.services.autofix.vibe_session_tailer._tail_vibe_session_events", lambda *_a: None)

    def fake_run_process(_cmd, **_kw):
        with log_file.open("a", encoding="utf-8") as fh:
            fh.write("ERROR HTTP 429 Too Many Requests from Mistral\n")
        return SimpleNamespace(returncode=1, output="", timed_out=False, duration_s=1.2)

    monkeypatch.setattr(vibe_runner, "run_process", fake_run_process)
    res = vibe_runner.run_vibe("prompt", tmp_path, {"VIBE_HOME": str(vibe_home)}, label="fixer")
    assert res.rate_limited is True
    assert res.ok is False


def test_engine_does_not_count_rate_limit_as_repair_attempt(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "mod.py").write_text("def broken(x):\n    return x\n", encoding="utf-8")

    monkeypatch.setattr(engine, "find_vibe_command", lambda: ["fake-vibe"])
    monkeypatch.setattr(engine, "build_replay_bundle", lambda *_a, **_kw: {"notes": []})
    monkeypatch.setattr(engine, "replay_summary", lambda *_a, **_kw: {})
    monkeypatch.setattr(engine, "install_plugin", lambda *_a, **_kw: None)
    monkeypatch.setattr(engine, "run_regression_gate", lambda *_a, **_kw: {"passed": True, "ran": False, "summary": "ok"})
    monkeypatch.setattr(engine, "import_check", lambda *_a, **_kw: {"passed": True, "skipped": True, "output": ""})
    monkeypatch.setattr(engine, "lint_findings", lambda *_a, **_kw: None)
    monkeypatch.setattr(engine, "type_findings", lambda *_a, **_kw: None)
    monkeypatch.setattr(engine, "create_verification_sandbox", lambda _r, _id: (repo, {}))
    monkeypatch.setattr(engine, "pytest_command_text", lambda *_a, **_kw: "pytest")
    monkeypatch.setattr(engine, "cleanup_verification_sandbox", lambda *_a, **_kw: None)
    monkeypatch.setattr(engine.runs, "save_log", lambda *_a, **_kw: None)

    vibe_calls = 0

    def fake_vibe(*_a, label="", **_kw):
        nonlocal vibe_calls
        vibe_calls += 1
        if label == "test author":
            return vibe_runner.VibeRun(0, "ok", False, 0.1, False, rate_limited=False)
        return vibe_runner.VibeRun(1, "429", False, 0.2, False, rate_limited=True)

    monkeypatch.setattr(engine, "run_vibe", fake_vibe)
    monkeypatch.setattr(
        "app.core.config.AUTOFIX_MAX_TEST_ROUNDS", 1,
    )
    monkeypatch.setattr(
        "app.core.config.AUTOFIX_MAX_FIX_ATTEMPTS", 3,
    )
    req = engine.VerifyRequest(
        target_file="mod.py",
        failing_component="broken",
        custom_repo_path=str(repo),
        callable_metadata={"function_name": "broken", "module_path": "mod"},
        check_remote_base=False,
    )
    result = engine.run_verification(req)
    assert result["verification_level"] == "failed"
    assert result["error"] == MISTRAL_BUSY_MESSAGE
    assert result["attempts"] == 0
    assert inspect.isfunction(engine.run_verification)
