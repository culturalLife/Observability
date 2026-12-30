"""Offline tests for Part 3: NeMo Switchyard model routing, isolated VIBE_HOME, and unified tailer."""

from __future__ import annotations

import json
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, List

import httpx
import pytest

from app.core.exceptions import MISTRAL_BUSY_MESSAGE
from app.integrations.mistral import rate_limiter
from app.services.autofix import fix_history, vibe_session_tailer
from app.services.autofix.model_routing import (
    DefectClassification,
    DefectRouter,
    build_classification_input,
    classify_defect,
    extract_function_source,
    load_routing_config,
    select_model,
)
from app.services.autofix.verification import engine, runs, vibe_runner


def _chat_response(target: str, reason: str) -> Dict[str, Any]:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 1,
        "model": "mistral-5-0-nano",
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": json.dumps({"reason": reason, "decision": {"target": target}}),
                },
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70},
    }


def test_routes_toml_compiles_with_switchyard() -> None:
    cfg = load_routing_config()
    assert cfg.default_class == "complex"
    assert cfg.judge_client.api_key_env == "MISTRAL_SANDBOX_API_KEY"
    assert cfg.judge_client.reasoning_effort == "low"
    assert cfg.target_models["judge"] == "mistral-5-0-nano"
    assert cfg.target_models["nano"] == "mistral-5-0-nano"
    assert cfg.target_models["flash"] == "mistral-5-0-flash"


@pytest.mark.parametrize(
    ("defect_class", "attempt", "expected_alias", "expected_thinking"),
    [
        ("simple", 1, "mistral-5-nano", "low"),
        ("simple", 2, "mistral-5-nano", "high"),
        ("simple", 3, "mistral-5-flash", "high"),
        ("simple", 4, "mistral-5-flash", "high"),
        ("complex", 1, "mistral-5-flash", "high"),
        ("complex", 2, "mistral-5-flash", "max"),
        ("complex", 3, "mistral-5-flash", "max"),
    ],
)
def test_ladder_matrix(
    defect_class: str,
    attempt: int,
    expected_alias: str,
    expected_thinking: str,
) -> None:
    targets = {"nano": "mistral-5-0-nano", "flash": "mistral-5-0-flash"}
    step = select_model("on", defect_class, attempt, targets=targets, fallback_model="mistral-large-4")
    assert step.routed is True
    assert step.alias == expected_alias
    assert step.thinking == expected_thinking


@pytest.mark.parametrize("mode", ["off", "shadow"])
def test_ladder_off_and_shadow_keep_fallback_model(mode: str) -> None:
    targets = {"nano": "mistral-5-0-nano", "flash": "mistral-5-0-flash"}
    step = select_model(mode, "simple", 1, targets=targets, fallback_model="mistral-large-4")
    assert step.routed is False
    assert step.alias == "mistral-large-4"
    assert step.thinking is None


def test_router_classifies_simple_and_complex() -> None:
    cfg = load_routing_config()

    async def simple_judge(_body: Dict[str, Any], _client: Any) -> Dict[str, Any]:
        return _chat_response("simple", "Single missing dict key guard.")

    async def complex_judge(_body: Dict[str, Any], _client: Any) -> Dict[str, Any]:
        return _chat_response("complex", "Async race condition.")

    r_simple = DefectRouter(cfg, judge_caller=simple_judge).classify("task", function_count=1)
    assert r_simple.defect_class == "simple"
    assert r_simple.used_judge is True
    assert r_simple.used_fallback is False
    assert "missing dict key" in r_simple.reason

    r_complex = DefectRouter(cfg, judge_caller=complex_judge).classify("task", function_count=1)
    assert r_complex.defect_class == "complex"
    assert r_complex.used_judge is True
    assert r_complex.used_fallback is False


def test_router_skips_judge_for_multiple_functions() -> None:
    called = False

    async def should_not_run(_body: Dict[str, Any], _client: Any) -> Dict[str, Any]:
        nonlocal called
        called = True
        return _chat_response("simple", "wrong")

    router = DefectRouter(load_routing_config(), judge_caller=should_not_run)
    res = classify_defect(
        defect_type="exception",
        exception_text="KeyError: 'x'",
        root_cause="bad",
        proposed_fix="fix",
        function_count=2,
        function_code="def a(): pass",
        router=router,
    )
    assert called is False
    assert res.defect_class == "complex"
    assert res.used_judge is False
    assert res.used_fallback is False


def test_router_fails_open_to_complex_on_judge_error() -> None:
    async def broken_judge(_body: Dict[str, Any], _client: Any) -> Dict[str, Any]:
        raise RuntimeError("judge exploded")

    router = DefectRouter(load_routing_config(), judge_caller=broken_judge)
    res = router.classify("task", function_count=1)
    assert res.defect_class == "complex"
    assert res.used_judge is True
    assert res.used_fallback is True
    assert "judge exploded" in (res.error or "")


JUDGE_CHAIN = ["mistral-5-0-nano", "mistral-large-4", "mistral-medium-latest", "mistral-small-latest"]


def _with_content(content: Any, finish_reason: str = "stop") -> Dict[str, Any]:
    raw = _chat_response("simple", "x")
    raw["choices"][0]["message"]["content"] = content
    raw["choices"][0]["finish_reason"] = finish_reason
    return raw


def _reasoning_reply(text: str, finish_reason: str = "stop") -> Dict[str, Any]:
    """The reply shape Mistral returns when reasoning is on."""
    return _with_content(
        [
            {"type": "thinking", "thinking": [{"type": "text", "text": 'maybe {"decision": {"target": "complex"}}'}]},
            {"type": "text", "text": text},
        ],
        finish_reason,
    )


VERDICT = json.dumps({"reason": "One missing key.", "decision": {"target": "simple"}})


@pytest.mark.parametrize("raw", [_reasoning_reply(VERDICT), _with_content(f"```json\n{VERDICT}\n```")])
def test_router_reads_reasoning_and_fenced_replies(raw: Dict[str, Any]) -> None:
    async def judge(_body: Dict[str, Any], _client: Any) -> Dict[str, Any]:
        return raw

    res = DefectRouter(load_routing_config(), judge_caller=judge).classify("task")
    assert (res.defect_class, res.reason, res.used_fallback) == ("simple", "One missing key.", False)
    assert res.judge_model == "mistral-5-0-nano"


def test_routes_toml_gives_the_judge_fallbacks_and_room_to_reason() -> None:
    cfg = load_routing_config()
    assert cfg.judge_models == JUDGE_CHAIN
    sent: List[Dict[str, Any]] = []

    async def judge(body: Dict[str, Any], _client: Any) -> Dict[str, Any]:
        sent.append(body)
        return _chat_response("simple", "ok")

    DefectRouter(cfg, judge_caller=judge).classify("task")
    assert sent[0].get("max_completion_tokens", sent[0].get("max_tokens")) >= 2000


@pytest.mark.parametrize("answering", [1, 2, 3])
def test_router_asks_the_next_judge_when_one_gives_no_verdict(answering: int) -> None:
    asked: List[str] = []

    async def judge(body: Dict[str, Any], _client: Any) -> Dict[str, Any]:
        asked.append(body["model"])
        if len(asked) == 1:
            return _reasoning_reply(VERDICT[:20], "length")  # cut off by the token limit
        if len(asked) <= answering:
            raise RuntimeError("HTTP 503")
        return _chat_response("simple", "ok")

    res = DefectRouter(load_routing_config(), judge_caller=judge).classify("task")
    assert asked == JUDGE_CHAIN[: answering + 1]
    assert res.defect_class == "simple" and res.used_fallback is False
    assert res.judge_model == JUDGE_CHAIN[answering]
    assert [a["ok"] for a in res.judge_attempts] == [False] * answering + [True]
    assert "finish_reason=length" in res.judge_attempts[0]["detail"]


def test_router_defaults_to_complex_when_every_judge_fails() -> None:
    asked: List[str] = []

    async def judge(body: Dict[str, Any], _client: Any) -> Dict[str, Any]:
        asked.append(body["model"])
        raise RuntimeError("down")

    res = DefectRouter(load_routing_config(), judge_caller=judge).classify("task")
    assert asked == JUDGE_CHAIN  # each judge once, no loops
    assert res.defect_class == "complex" and res.used_fallback is True and res.judge_model is None
    assert len(res.to_dict()["judge_attempts"]) == 4


def test_router_starts_no_new_judge_after_the_deadline() -> None:
    asked: List[str] = []

    async def slow_judge(body: Dict[str, Any], _client: Any) -> Dict[str, Any]:
        asked.append(body["model"])
        time.sleep(0.06)
        raise RuntimeError("timeout")

    cfg = replace(load_routing_config(), judge_deadline_ms=50)
    res = DefectRouter(cfg, judge_caller=slow_judge).classify("task")
    assert asked == JUDGE_CHAIN[:1]
    assert res.defect_class == "complex" and res.used_fallback is True


def test_judge_call_drops_reasoning_effort_when_the_model_refuses_it(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.autofix.model_routing import router as router_mod

    bodies: List[Dict[str, Any]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        if "reasoning_effort" in body:
            return httpx.Response(400, json={"message": "reasoning_effort low is not supported for this model"})
        return httpx.Response(200, json=_chat_response("simple", "ok"))

    real_client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(answer), **kw))
    monkeypatch.setattr("app.core.config.MISTRAL_SANDBOX_API_KEY", "test-sandbox-key")
    monkeypatch.setattr(rate_limiter, "_default_limiter", rate_limiter.RateLimiter(max_retries=0, max_wait_s=5.0))

    out = router_mod._post_judge_chat({"model": "mistral-small-latest"}, load_routing_config().judge_client)
    assert out["id"] == "chatcmpl-test"
    assert ["reasoning_effort" in b for b in bodies] == [True, False]


def test_extract_function_source_and_classification_payload() -> None:
    src = "def other():\n    return 1\n\ndef target(d):\n    return d['a']\n"
    extracted = extract_function_source(src, "target")
    assert "def target(d):" in extracted
    assert "def other():" not in extracted

    payload = json.loads(
        build_classification_input(
            defect_type="exception",
            exception_text="KeyError: 'a'",
            root_cause="Missing key check",
            proposed_fix="Use d.get('a')",
            function_count=1,
            function_code=extracted,
        )
    )
    assert set(payload.keys()) == {
        "defect_type",
        "exception",
        "root_cause",
        "proposed_fix",
        "function_count",
        "function_code",
    }


def test_post_judge_chat_sets_reasoning_effort_and_uses_rate_limiter(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.autofix.model_routing import router as router_mod

    captured: Dict[str, Any] = {}
    calls: List[str] = []

    class FakeResponse:
        status_code = 200
        headers: Dict[str, str] = {}

        def raise_for_status(self) -> None:
            pass

        def json(self) -> Dict[str, Any]:
            return _chat_response("simple", "ok")

        def close(self) -> None:
            pass

    class FakeClient:
        def __init__(self, **_kw: Any) -> None:
            pass

        def __enter__(self) -> "FakeClient":
            return self

        def __exit__(self, *_a: Any) -> None:
            pass

        def post(self, url: str, *, json: Dict[str, Any], headers: Dict[str, str]) -> FakeResponse:
            calls.append(url)
            captured["url"] = url
            captured["json"] = json
            captured["headers"] = headers
            return FakeResponse()

    monkeypatch.setattr(httpx, "Client", FakeClient)
    monkeypatch.setattr("app.core.config.MISTRAL_SANDBOX_API_KEY", "test-sandbox-key")
    limiter = rate_limiter.RateLimiter(max_concurrency=2, max_retries=1, max_wait_s=5.0)
    monkeypatch.setattr(rate_limiter, "_default_limiter", limiter)

    cfg = load_routing_config()
    out = router_mod._post_judge_chat(
        {"model": "mistral-5-0-nano", "messages": [{"role": "user", "content": "hi"}], "max_completion_tokens": 120},
        cfg.judge_client,
    )
    assert out["id"] == "chatcmpl-test"
    assert captured["json"]["max_tokens"] == 120
    assert "max_completion_tokens" not in captured["json"]
    assert captured["json"]["reasoning_effort"] == "low"
    assert captured["headers"]["Authorization"] == "Bearer test-sandbox-key"
    assert calls == [f"{cfg.judge_client.base_url}/chat/completions"]


def test_unified_tailer_and_usage_reader(tmp_path: Path) -> None:
    session_dir = tmp_path / "logs" / "session" / "unified" / "abc-123"
    journal_dir = session_dir / "journal"
    journal_dir.mkdir(parents=True)
    meta = {
        "session_id": "abc-123",
        "config": {"active_model": "mistral-5-nano", "model_name": "mistral-5-0-nano"},
        "token_usage": {
            "input_tokens": 1200,
            "output_tokens": 300,
            "cached_input_tokens": 400,
            "total_tokens": 1500,
        },
    }
    (session_dir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    journal_event = {
        "type": "action_result",
        "payload": {
            "result": {
                "result": {
                    "parts": [
                        {"type": "reasoning", "content": [{"text": "Checking the bug first."}]},
                        {"type": "tool_call", "name": "read_file", "arguments_json": '{"path":"a.py"}'},
                    ]
                }
            }
        },
    }
    (journal_dir / "0000000000000001.jsonl").write_text(json.dumps(journal_event) + "\n", encoding="utf-8")

    events: List[Dict[str, Any]] = []
    stop = threading.Event()
    t = threading.Thread(
        target=vibe_session_tailer._tail_vibe_session_events,
        args=(time.time(), stop, events.append, tmp_path),
        daemon=True,
    )
    t.start()
    deadline = time.time() + 3.0
    while time.time() < deadline and not any(e.get("kind") == "tool_call" for e in events):
        time.sleep(0.05)
    stop.set()
    t.join(timeout=2.0)

    kinds = [e.get("kind") for e in events]
    assert "session_connected" in kinds
    assert "reasoning" in kinds
    assert "tool_call" in kinds

    usage = vibe_session_tailer.read_session_usage(tmp_path)
    assert usage["total_tokens"] == 1500
    assert usage["input_tokens"] == 1200
    assert usage["output_tokens"] == 300
    assert usage["active_model"] == "mistral-5-nano"


def test_run_vibe_writes_isolated_config_passes_flags_and_keeps_vibe_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_vibe = tmp_path / "fake_vibe.py"
    capture_file = tmp_path / "captured.json"
    fake_vibe.write_text(
        "\n".join([
            "import json, os, sys",
            "from pathlib import Path",
            "vh = Path(os.environ['VIBE_HOME'])",
            "sdir = vh / 'logs' / 'session' / 'unified' / 'sess-1'",
            "sdir.mkdir(parents=True, exist_ok=True)",
            "(sdir / 'meta.json').write_text(json.dumps({",
            "    'session_id': 'sess-1',",
            "    'config': {'active_model': 'mistral-5-nano', 'model_name': 'mistral-5-0-nano'},",
            "    'token_usage': {'input_tokens': 100, 'output_tokens': 40, 'total_tokens': 140, 'cached_input_tokens': 0},",
            "}), encoding='utf-8')",
            f"Path({str(capture_file)!r}).write_text(json.dumps({{'argv': sys.argv[1:], 'vibe_home': str(vh)}}), encoding='utf-8')",
        ]),
        encoding="utf-8",
    )
    monkeypatch.setattr("app.core.config.AUTOFIX_VIBE_BIN", str(fake_vibe))
    monkeypatch.setattr("app.core.config.MISTRAL_SANDBOX_API_KEY", "fake-key")
    monkeypatch.setattr("app.core.config.MISTRAL_SANDBOX_BASE_URL", "https://api.mistral.ai/v1")

    vibe_home = tmp_path / "run_1" / "vibe_home" / "fixer_1"
    res = vibe_runner.run_vibe(
        "fix it",
        tmp_path,
        {},
        label="fixer",
        model="mistral-5-nano",
        model_id="mistral-5-0-nano",
        thinking="low",
        vibe_home=vibe_home,
    )
    assert res.ok
    assert res.model == "mistral-5-nano"
    assert res.thinking == "low"
    assert res.tokens == {"input_tokens": 100, "output_tokens": 40, "cached_input_tokens": 0, "total_tokens": 140}
    assert (vibe_home / "config.toml").exists()
    cfg_text = (vibe_home / "config.toml").read_text(encoding="utf-8")
    assert 'active_model = "mistral-5-nano"' in cfg_text
    assert 'api_key_env_var = "MISTRAL_SANDBOX_API_KEY"' in cfg_text
    captured = json.loads(capture_file.read_text(encoding="utf-8"))
    assert "--model" in captured["argv"] and "mistral-5-nano" in captured["argv"]
    assert "--thinking" in captured["argv"] and "low" in captured["argv"]
    assert Path(captured["vibe_home"]) == vibe_home


SESSION_LOCKED = (
    "WARNING Unified session open failed Traceback ... PermissionError: [WinError 5] Access is denied: 'tmp/package-1'"
)


@pytest.mark.parametrize(
    ("log_text", "failures", "expected_starts", "ok"),
    [
        (SESSION_LOCKED, 1, 2, True),  # a short file lock: started again
        (SESSION_LOCKED, 9, 3, False),  # still locked: gives up after two retries
        ("WARNING Model call failed httpStatus 500", 9, 1, False),  # other failures are not repeated
    ],
)
def test_run_vibe_starts_again_when_windows_locks_its_session_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, log_text: str, failures: int, expected_starts: int, ok: bool
) -> None:
    vibe_home = tmp_path / "vibe_home"
    starts: List[int] = []

    def fake_run(*_a: Any, **_k: Any) -> vibe_runner.ProcResult:
        starts.append(1)
        if len(starts) <= failures:
            log_file = vibe_home / "logs" / "vibe.log"
            log_file.parent.mkdir(parents=True, exist_ok=True)
            with log_file.open("a", encoding="utf-8") as fh:
                fh.write(log_text + "\n")
            return vibe_runner.ProcResult(1, "Error", False, 0.1)
        return vibe_runner.ProcResult(0, "done", False, 0.1)

    monkeypatch.setattr(vibe_runner, "find_vibe_command", lambda: ["vibe"])
    monkeypatch.setattr(vibe_runner, "run_process", fake_run)
    monkeypatch.setattr(vibe_runner, "_STARTUP_RETRY_DELAYS_S", (0.0, 0.0))
    res = vibe_runner.run_vibe("fix it", tmp_path, {}, label="fixer", vibe_home=vibe_home)
    assert len(starts) == expected_starts
    assert res.ok is ok


@pytest.mark.parametrize("mode", ["off", "shadow", "on"])
def test_engine_records_routing_across_modes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "mod.py").write_text("def foo(x):\n    return x['a']\n", encoding="utf-8")
    runs_dir = tmp_path / "runs"

    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    (sandbox / "mod.py").write_text("def foo(x):\n    return x['a']\n", encoding="utf-8")

    monkeypatch.setattr("app.core.config.AUTOFIX_RUNS_DIR", str(runs_dir))
    monkeypatch.setattr("app.core.config.AUTOFIX_ROUTING", mode)
    monkeypatch.setattr("app.core.config.AUTOFIX_MAX_TEST_ROUNDS", 1)
    monkeypatch.setattr("app.core.config.AUTOFIX_MAX_FIX_ATTEMPTS", 2)
    monkeypatch.setattr("app.core.config.AUTOFIX_LLM_SUMMARY", False)
    monkeypatch.setattr("app.core.config.VIBE_MODEL", "mistral-large-4")
    monkeypatch.setattr(engine, "find_vibe_command", lambda: [sys.executable])
    monkeypatch.setattr(engine, "create_verification_sandbox", lambda _r, _s: (sandbox, {}))
    monkeypatch.setattr(engine, "cleanup_verification_sandbox", lambda _s: None)
    monkeypatch.setattr(engine, "forget_sandbox", lambda _s: None)
    monkeypatch.setattr(engine, "install_plugin", lambda _s: None)
    monkeypatch.setattr(engine, "pytest_command_text", lambda _s, _e: "pytest")
    monkeypatch.setattr(engine, "run_regression_gate", lambda *_a, **_k: {"timed_out": False, "summary": "ok", "failed": []})
    monkeypatch.setattr(engine, "import_check", lambda *_a, **_k: {"ok": True})
    monkeypatch.setattr(engine, "lint_findings", lambda *_a, **_k: [])
    monkeypatch.setattr(engine, "type_findings", lambda *_a, **_k: [])
    monkeypatch.setattr(engine, "_run_gates", lambda **_k: ([{"gate": "g", "name": "g", "passed": False, "detail": "fail"}], "fail", {}))
    monkeypatch.setattr(engine, "get_routing_targets", lambda: {"nano": "mistral-5-0-nano", "flash": "mistral-5-0-flash"})

    classify_calls: List[int] = []

    def fake_classify(**_kw: Any) -> DefectClassification:
        classify_calls.append(1)
        return DefectClassification(
            defect_class="simple",
            reason="One missing key.",
            used_judge=True,
            used_fallback=False,
            latency_ms=420.0,
            judge_model="mistral-5-0-nano",
        )

    monkeypatch.setattr(engine, "classify_defect", fake_classify)

    vibe_calls: List[Dict[str, Any]] = []

    def fake_vibe(_prompt: str, _workdir: Path, _env: Dict[str, str], **kw: Any) -> vibe_runner.VibeRun:
        vibe_calls.append(kw)
        return vibe_runner.VibeRun(
            0, "ok", False, 1.5, False,
            model=kw.get("model") or "mistral-large-4",
            thinking=kw.get("thinking"),
            vibe_home=str(kw.get("vibe_home")) if kw.get("vibe_home") else None,
            tokens={"input_tokens": 50, "output_tokens": 10, "cached_input_tokens": 0, "total_tokens": 60},
        )

    monkeypatch.setattr(engine, "run_vibe", fake_vibe)

    req = engine.VerifyRequest(
        target_file="mod.py",
        failing_component="foo",
        root_cause="Missing key check",
        actionable_fix="Use x.get('a')",
        custom_repo_path=str(repo),
        check_remote_base=False,
        replay_bundle={"schema": "autofix-replay/1", "exception": {"type": "KeyError", "message": "'a'"}},
    )
    result = engine.run_verification(req)
    routing = result["routing"]
    assert routing["mode"] == mode
    assert len(routing["attempts"]) == 3  # 1 author + 2 fixer

    if mode == "off":
        assert classify_calls == []
        assert all(c.get("model") is None for c in vibe_calls)
    elif mode == "shadow":
        assert len(classify_calls) == 1
        assert routing["defect_class"] == "simple"
        assert all(c.get("model") is None for c in vibe_calls)
    else:
        assert len(classify_calls) == 1
        assert routing["defect_class"] == "simple"
        assert (vibe_calls[0]["model"], vibe_calls[0]["thinking"]) == ("mistral-5-nano", "low")  # author #1
        assert (vibe_calls[1]["model"], vibe_calls[1]["thinking"]) == ("mistral-5-nano", "low")  # fixer #1
        assert (vibe_calls[2]["model"], vibe_calls[2]["thinking"]) == ("mistral-5-nano", "high")  # fixer #2
        assert "vibe_home" in str(vibe_calls[0]["vibe_home"])

    summary = fix_history.verification_summary(result)
    assert summary["routing"]["mode"] == mode
    saved = runs.load_run(result["run_id"])
    assert saved["routing"]["mode"] == mode


def test_engine_rate_limit_does_not_escalate_or_count_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "mod.py").write_text("def foo(x):\n    return x['a']\n", encoding="utf-8")
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    (sandbox / "mod.py").write_text("def foo(x):\n    return x['a']\n", encoding="utf-8")

    monkeypatch.setattr("app.core.config.AUTOFIX_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr("app.core.config.AUTOFIX_ROUTING", "on")
    monkeypatch.setattr("app.core.config.AUTOFIX_MAX_TEST_ROUNDS", 1)
    monkeypatch.setattr("app.core.config.AUTOFIX_MAX_FIX_ATTEMPTS", 3)
    monkeypatch.setattr("app.core.config.VIBE_MODEL", "mistral-large-4")
    monkeypatch.setattr(engine, "find_vibe_command", lambda: [sys.executable])
    monkeypatch.setattr(engine, "create_verification_sandbox", lambda _r, _s: (sandbox, {}))
    monkeypatch.setattr(engine, "cleanup_verification_sandbox", lambda _s: None)
    monkeypatch.setattr(engine, "forget_sandbox", lambda _s: None)
    monkeypatch.setattr(engine, "install_plugin", lambda _s: None)
    monkeypatch.setattr(engine, "pytest_command_text", lambda _s, _e: "pytest")
    monkeypatch.setattr(engine, "run_regression_gate", lambda *_a, **_k: {"timed_out": False, "summary": "ok", "failed": []})
    monkeypatch.setattr(engine, "import_check", lambda *_a, **_k: {"ok": True})
    monkeypatch.setattr(engine, "lint_findings", lambda *_a, **_k: [])
    monkeypatch.setattr(engine, "type_findings", lambda *_a, **_k: [])
    monkeypatch.setattr(engine, "get_routing_targets", lambda: {"nano": "mistral-5-0-nano", "flash": "mistral-5-0-flash"})
    monkeypatch.setattr(
        engine, "classify_defect",
        lambda **_k: DefectClassification("simple", "easy", True, False, 100.0, "mistral-5-0-nano"),
    )

    def busy_vibe(_prompt: str, _workdir: Path, _env: Dict[str, str], **kw: Any) -> vibe_runner.VibeRun:
        return vibe_runner.VibeRun(1, "429", False, 1.0, False, rate_limited=True, model=kw.get("model"), thinking=kw.get("thinking"))

    monkeypatch.setattr(engine, "run_vibe", busy_vibe)
    res = engine.run_verification(
        engine.VerifyRequest(
            target_file="mod.py",
            failing_component="foo",
            custom_repo_path=str(repo),
            check_remote_base=False,
            replay_bundle={"schema": "autofix-replay/1"},
        )
    )
    assert res["error"] == MISTRAL_BUSY_MESSAGE
    assert res["attempts"] == 0
    assert res["routing"]["defect_class"] == "simple"
    assert res["routing"]["attempts"][0]["rate_limited"] is True
