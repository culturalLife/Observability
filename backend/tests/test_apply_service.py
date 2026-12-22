"""
Applying a verified run: one atomic commit through the Git Data API, never over newer code.
GitHub is replaced by an httpx MockTransport; runs live in a temporary folder.
"""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Any, Dict, List

import httpx
import pytest

import app.core.config as config
from app.services.autofix import apply_service
from app.services.autofix.apply_service import ApplyRefused, apply_verified_run
from app.services.autofix.verification import runs

TARGET = "src/claims/activities.py"
BASE = "def compute_payout(a, d):\n    return a + d\n"
PATCHED = "def compute_payout(a, d):\n    return max(a - d, 0)\n"
TEST_FILE = "tests/autofix/test_compute_payout_abc.py"


class FakeGitHub:
    def __init__(self, remote_files: Dict[str, str]):
        self.remote = dict(remote_files)
        self.requests: List[httpx.Request] = []
        self.blobs: Dict[str, str] = {}
        self.tree_entries: List[Dict[str, Any]] = []
        self.ref_updates: List[Dict[str, Any]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if request.method == "GET" and "/contents/" in path:
            rel = path.split("/contents/", 1)[1]
            if rel not in self.remote:
                return httpx.Response(404, json={"message": "Not Found"})
            return httpx.Response(200, json={"content": base64.b64encode(self.remote[rel].encode()).decode()})
        if request.method == "GET" and path.endswith("/git/ref/heads/dev"):
            return httpx.Response(200, json={"object": {"sha": "head0"}})
        if request.method == "GET" and path.endswith("/git/commits/head0"):
            return httpx.Response(200, json={"tree": {"sha": "tree0"}})
        if request.method == "POST" and path.endswith("/git/blobs"):
            sha = f"blob{len(self.blobs)}"
            self.blobs[sha] = json.loads(request.content)["content"]
            return httpx.Response(201, json={"sha": sha})
        if request.method == "POST" and path.endswith("/git/trees"):
            body = json.loads(request.content)
            assert body["base_tree"] == "tree0"
            self.tree_entries = body["tree"]
            return httpx.Response(201, json={"sha": "tree1"})
        if request.method == "POST" and path.endswith("/git/commits"):
            body = json.loads(request.content)
            assert body["parents"] == ["head0"]
            return httpx.Response(201, json={"sha": "commit1"})
        if request.method == "PATCH" and path.endswith("/git/refs/heads/dev"):
            body = json.loads(request.content)
            self.ref_updates.append(body)
            return httpx.Response(200, json={"object": {"sha": body["sha"]}})
        return httpx.Response(500, json={"message": f"unexpected {request.method} {path}"})

    def committed(self) -> Dict[str, str]:
        return {e["path"]: self.blobs[e["sha"]] for e in self.tree_entries}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "AUTOFIX_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr(config, "GITHUB_PAT", "test-token")
    monkeypatch.setattr(config, "DEFAULT_GITHUB_REPO", "acme/shop")
    local = tmp_path / "local"
    (local / "src/claims").mkdir(parents=True)
    (local / TARGET).write_text(BASE, encoding="utf-8")
    monkeypatch.setattr(config, "LOCAL_REPO_PATH", str(local))

    def make_run(level: str = "reproduced_and_fixed", base: str = BASE, **extra: Any) -> str:
        run_id = runs.new_run_id()
        files = {TARGET: PATCHED, TEST_FILE: "def test_x():\n    assert True\n"}
        for rel, text in files.items():
            runs.save_repo_file(run_id, rel, text)
        runs.write_run(run_id, {
            "run_id": run_id, "verification_level": level, "target_file": TARGET, "repo_path": str(local),
            "base_sha256": hashlib.sha256(base.encode()).hexdigest(), "files": sorted(files),
            "test_file": TEST_FILE, "applied": None,
            "result": {"duration_ms": 1000, "tests": [], "gates": [], "summary_text": "ok"}, **extra,
        })
        return run_id

    def use_github(remote: Dict[str, str]) -> FakeGitHub:
        gh = FakeGitHub(remote)
        real_client = httpx.Client
        monkeypatch.setattr(apply_service.httpx, "Client",
                            lambda **kw: real_client(transport=httpx.MockTransport(gh.handler), headers=kw.get("headers")))
        return gh

    return make_run, use_github, local


def test_applies_fix_and_test_in_one_commit(setup):
    make_run, use_github, local = setup
    run_id = make_run()
    gh = use_github({TARGET: BASE})
    result = apply_verified_run(run_id, trace_id="t1", failing_component="compute_payout")

    assert result["commit_sha"] == "commit1"
    assert gh.committed() == {TARGET: PATCHED, TEST_FILE: "def test_x():\n    assert True\n"}
    assert gh.ref_updates == [{"sha": "commit1", "force": False}]
    assert (local / TARGET).read_text(encoding="utf-8") == PATCHED
    assert (local / TEST_FILE).exists()
    assert runs.load_run(run_id)["applied"]["commit_sha"] == "commit1"
    with pytest.raises(ApplyRefused, match="already applied"):
        apply_verified_run(run_id, trace_id="t1", failing_component="compute_payout")


def test_refuses_when_dev_changed_since_verification(setup):
    make_run, use_github, _ = setup
    run_id = make_run()
    gh = use_github({TARGET: BASE + "\n# someone else's change\n"})
    with pytest.raises(ApplyRefused, match="changed since this fix was verified"):
        apply_verified_run(run_id, trace_id="t1", failing_component="compute_payout")
    assert gh.ref_updates == []


def test_unverified_patch_needs_review(setup):
    make_run, use_github, _ = setup
    run_id = make_run(level="unverified_patch")
    use_github({TARGET: BASE})
    with pytest.raises(ApplyRefused, match="reviewed"):
        apply_verified_run(run_id, trace_id="t1", failing_component="compute_payout")
    result = apply_verified_run(run_id, trace_id="t1", failing_component="compute_payout", reviewed_unverified=True)
    assert result["verification_level"] == "unverified_patch"


def test_failed_run_is_never_applied(setup):
    make_run, use_github, _ = setup
    run_id = make_run(level="failed")
    use_github({TARGET: BASE})
    with pytest.raises(ApplyRefused, match="did not produce a usable patch"):
        apply_verified_run(run_id, trace_id="t1", failing_component="compute_payout", reviewed_unverified=True)


def test_stacked_run_requires_parent_first(setup):
    make_run, use_github, _ = setup
    parent = make_run()
    child = make_run(base=PATCHED, stacked_on=parent)
    use_github({TARGET: BASE})
    with pytest.raises(ApplyRefused, match="apply that run first"):
        apply_verified_run(child, trace_id="t1", failing_component="compute_payout")


def test_commit_keeps_remote_crlf_and_bootstraps_pyproject(setup):
    make_run, use_github, _ = setup
    run_id = make_run(conftest_bootstrapped=True)
    gh = use_github({TARGET: BASE.replace("\n", "\r\n"), "pyproject.toml": "[project]\nname = 'shop'\n"})
    result = apply_verified_run(run_id, trace_id="t1", failing_component="compute_payout")
    committed = gh.committed()
    assert committed[TARGET] == PATCHED.replace("\n", "\r\n")
    assert '[dependency-groups]\ndev = ["pytest>=8"]' in committed["pyproject.toml"]
    assert any("pyproject" in n for n in result["notes"])
