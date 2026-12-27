"""
app/services/autofix/apply_service.py
-------------------------------------
Applies a verified Auto-Fix run (human-approved): one commit on the `dev` branch with every
file of the run — the patched target file, its regression test, the replay fixture and,
the first time, the shared tests/autofix/conftest.py.

Safety:
  * only runs at level reproduced_and_fixed, or unverified_patch with reviewed_unverified=True;
  * stale-base guard: the target file on `dev` must still be exactly the version the fix was
    verified against (otherwise someone changed it since; re-verify instead of overwriting);
  * the commit is built with the Git Data API (blobs → tree → commit → ref) so all files land
    atomically, and the ref update is a fast-forward (no force push);
  * the same files are written to LOCAL_REPO_PATH when the local copy still matches the base.
"""

from __future__ import annotations

import base64
import hashlib
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from app.core.exceptions import MistralAPIError
from app.services.autofix.verification import runs
from app.services.autofix.verification.verdict import LEVEL_LABELS, LEVEL_REPRODUCED, LEVEL_UNVERIFIED

log = logging.getLogger("mistral_obs.services.autofix_apply")

BRANCH = "dev"
_API = "https://api.github.com"


class ApplyRefused(ValueError):
    """The run cannot be applied as it is (wrong level, stale base, already applied)."""


def _normalise(text: str) -> str:
    return text.replace("\r\n", "\n")


def _sha256(text: str) -> str:
    return hashlib.sha256(_normalise(text).encode("utf-8")).hexdigest()


def _headers(token: str) -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _check(resp: httpx.Response, what: str) -> Dict[str, Any]:
    if resp.status_code not in (200, 201):
        raise RuntimeError(f"GitHub {what} failed ({resp.status_code}): {resp.text[:300]}")
    return resp.json()


def _remote_file(client: httpx.Client, owner: str, repo: str, path: str, ref: str) -> Optional[str]:
    r = client.get(f"{_API}/repos/{owner}/{repo}/contents/{path}", params={"ref": ref})
    if r.status_code == 404:
        return None
    data = _check(r, f"read {path}@{ref}")
    return base64.b64decode(data.get("content", "")).decode("utf-8", errors="replace")


def check_remote_base_match(
    target_repo: Optional[str],
    target_file: str,
    local_code: str,
    branch: str = BRANCH,
) -> Dict[str, Any]:
    """
    Compares the local target file hash against `branch` on GitHub before Vibe starts.
    Returns {"status": "matched" | "mismatch" | "missing_remote" | "skipped", "detail": str, ...}.
    """
    from app.core.config import DEFAULT_GITHUB_REPO, GITHUB_PAT
    from app.services.autofix.fix_agent_service import _split_repo

    repo_spec = (target_repo or DEFAULT_GITHUB_REPO or "").strip()
    if not GITHUB_PAT or not repo_spec:
        return {
            "status": "skipped",
            "detail": "Skipped: GITHUB_PAT or target repository is not configured.",
        }
    try:
        owner, repo_name = _split_repo(repo_spec)
    except Exception as exc:
        return {"status": "skipped", "detail": f"Skipped: {exc}"}

    local_hash = _sha256(local_code)
    try:
        with httpx.Client(timeout=15.0, headers=_headers(GITHUB_PAT)) as client:
            remote = _remote_file(client, owner, repo_name, target_file, branch)
    except Exception as exc:
        log.warning("[apply_service] Pre-flight remote check skipped for %s@%s: %s", target_file, branch, exc)
        return {"status": "skipped", "detail": f"Skipped: could not reach GitHub ({exc})."}

    if remote is None:
        return {
            "status": "missing_remote",
            "local_sha256": local_hash,
            "detail": f"{target_file} does not exist on {owner}/{repo_name}@{branch}.",
        }
    remote_hash = _sha256(remote)
    if remote_hash != local_hash:
        return {
            "status": "mismatch",
            "local_sha256": local_hash,
            "remote_sha256": remote_hash,
            "detail": (
                f"{target_file} differs from {owner}/{repo_name}@{branch} "
                f"(local {local_hash[:8]} vs remote {remote_hash[:8]}). "
                "Update the local checkout before verifying."
            ),
        }
    return {
        "status": "matched",
        "local_sha256": local_hash,
        "remote_sha256": remote_hash,
        "detail": f"{target_file} matches {owner}/{repo_name}@{branch} ({local_hash[:8]}).",
    }


def commit_files(
    client: httpx.Client,
    owner: str,
    repo: str,
    files: Dict[str, str],
    message: str,
    branch: str = BRANCH,
) -> Dict[str, Any]:
    """One commit on `branch` containing `files` ({repo path: text}). Fast-forward only."""
    ref = _check(client.get(f"{_API}/repos/{owner}/{repo}/git/ref/heads/{branch}"), f"read ref {branch}")
    head_sha = ref["object"]["sha"]
    head = _check(client.get(f"{_API}/repos/{owner}/{repo}/git/commits/{head_sha}"), "read head commit")
    tree_entries = []
    for path, text in sorted(files.items()):
        blob = _check(client.post(f"{_API}/repos/{owner}/{repo}/git/blobs",
                                  json={"content": text, "encoding": "utf-8"}), f"create blob {path}")
        tree_entries.append({"path": path, "mode": "100644", "type": "blob", "sha": blob["sha"]})
    tree = _check(client.post(f"{_API}/repos/{owner}/{repo}/git/trees",
                              json={"base_tree": head["tree"]["sha"], "tree": tree_entries}), "create tree")
    commit = _check(client.post(f"{_API}/repos/{owner}/{repo}/git/commits",
                                json={"message": message, "tree": tree["sha"], "parents": [head_sha]}), "create commit")
    _check(client.patch(f"{_API}/repos/{owner}/{repo}/git/refs/heads/{branch}",
                        json={"sha": commit["sha"], "force": False}), f"update {branch}")
    return {"commit_sha": commit["sha"], "parent_sha": head_sha, "files": sorted(files)}


def _pyproject_with_pytest(text: str) -> Optional[str]:
    """pyproject.toml with a dev dependency group holding pytest, or None if not safely possible."""
    if "pytest" in text:
        return None
    if "[dependency-groups]" in text:
        return None  # an existing group table: leave the edit to a person (noted in the result)
    return text.rstrip("\n") + '\n\n[dependency-groups]\ndev = ["pytest>=8"]\n'


def run_evidence_markdown(run: Dict[str, Any]) -> str:
    """PR-body section describing how a run verified its fix."""
    result = run.get("result") or {}
    level = run.get("verification_level", "")
    lines = [
        f"**Verification**: {LEVEL_LABELS.get(level, level)} · run `{run.get('run_id')}` · "
        f"{result.get('duration_ms', 0) // 1000}s",
        "",
    ]
    summary = result.get("summary_text")
    if summary:
        lines += ["> " + "\n> ".join(ln for ln in summary.splitlines() if ln.strip()), ""]
    tests = result.get("tests") or []
    if tests:
        lines += ["| Test | Role | Before fix | After fix |", "|:---|:---|:---|:---|"]
        for t in tests:
            lines.append(f"| `{t.get('nodeid')}` | {t.get('role')} | {t.get('before')} | {t.get('after')} |")
        lines.append("")
    gates = result.get("gates") or []
    if gates:
        lines.append("Gates: " + " · ".join(
            f"{g.get('name')} {'skipped' if g.get('skipped') else ('✅' if g.get('passed') else '❌')}" for g in gates
        ))
    if level == LEVEL_UNVERIFIED:
        lines += ["", "⚠️ No test reproduced the production failure; this patch was reviewed by a person before commit."]
    for warning in result.get("warnings") or []:
        lines += ["", f"⚠️ {warning}"]
    return "\n".join(lines)


def apply_verified_run(
    run_id: str,
    *,
    trace_id: str,
    failing_component: str,
    target_repo: Optional[str] = None,
    reviewed_unverified: bool = False,
    commit_title: Optional[str] = None,
) -> Dict[str, Any]:
    """Commits a verified run to `dev` (see module docstring). Returns the commit details."""
    from app.core.config import DEFAULT_GITHUB_REPO, GITHUB_PAT, LOCAL_REPO_PATH
    from app.services.autofix.fix_agent_service import _split_repo

    _origin = "apply_service.apply_verified_run"
    try:
        run = runs.load_run(run_id)
    except (FileNotFoundError, ValueError) as exc:
        raise ApplyRefused(str(exc)) from exc

    level = run.get("verification_level")
    if level not in (LEVEL_REPRODUCED, LEVEL_UNVERIFIED):
        raise ApplyRefused(f"Run {run_id} did not produce a usable patch ({level}).")
    if level == LEVEL_UNVERIFIED and not reviewed_unverified:
        raise ApplyRefused("This patch was not reproduced by a test. Confirm you reviewed the diff to commit it.")
    if run.get("applied"):
        applied = run["applied"]
        raise ApplyRefused(f"Run {run_id} was already applied in commit {applied.get('commit_sha', '?')[:7]}.")
    if not GITHUB_PAT:
        raise MistralAPIError("GITHUB_PAT (or GITHUB_TOKEN) is not configured in .env.", origin=_origin)

    target_file = run["target_file"]
    files = {rel: runs.read_repo_file(run_id, rel) for rel in run.get("files", [])}
    if target_file not in files:
        raise ApplyRefused(f"Run {run_id} has no patched copy of {target_file}.")

    base_hashes: Dict[str, str] = dict(run.get("base_sha256s") or {})
    if target_file not in base_hashes and run.get("base_sha256"):
        base_hashes[target_file] = str(run["base_sha256"])
    code_targets = [rel for rel in sorted(base_hashes) if rel in files] or [target_file]

    owner, repo_name = _split_repo(target_repo or DEFAULT_GITHUB_REPO)
    notes: List[str] = []
    remote_crlf_map: Dict[str, bool] = {}
    remote_hashes: Dict[str, str] = {}
    with httpx.Client(timeout=30.0, headers=_headers(GITHUB_PAT)) as client:
        for rel in code_targets:
            remote = _remote_file(client, owner, repo_name, rel, BRANCH)
            if remote is None:
                raise ApplyRefused(f"{rel} does not exist on {owner}/{repo_name}@{BRANCH}.")
            remote_crlf_map[rel] = "\r\n" in remote
            remote_hash = _sha256(remote)
            remote_hashes[rel] = remote_hash
            if rel == target_file and len(code_targets) == 1 and remote_hash == _sha256(files[rel]):
                raise ApplyRefused(f"{rel} on {BRANCH} already contains this fix.")
            expected_base = base_hashes.get(rel)
            if expected_base and remote_hash != expected_base:
                parent_id = run.get("stacked_on")
                if parent_id:
                    try:
                        parent_applied = bool(runs.load_run(parent_id).get("applied"))
                    except (FileNotFoundError, ValueError):
                        parent_applied = False
                    if not parent_applied:
                        raise ApplyRefused(f"This fix was verified on top of run {parent_id}; apply that run first.")
                raise ApplyRefused(
                    f"{rel} on {BRANCH} changed since this fix was verified (or the local checkout at "
                    f"LOCAL_REPO_PATH differs from {BRANCH}). Update the local checkout and verify again, so the "
                    f"fix is tested against the code it will land on."
                )
        if len(code_targets) > 1 and all(
            remote_hashes.get(rel) == _sha256(files[rel])
            for rel in code_targets
        ):
            raise ApplyRefused(f"All target files on {BRANCH} already contain this fix.")
        if run.get("conftest_bootstrapped"):
            pyproject = _remote_file(client, owner, repo_name, "pyproject.toml", BRANCH)
            if pyproject is not None:
                updated = _pyproject_with_pytest(pyproject)
                if updated:
                    files["pyproject.toml"] = updated
                    notes.append("Added pytest to the dev dependency group in pyproject.toml (run `uv lock` to update the lockfile).")
                elif "pytest" not in pyproject:
                    notes.append("Add pytest to the project's dev dependencies so the saved tests run in CI.")

        title = commit_title or f"fix({failing_component}): {LEVEL_LABELS.get(level, level).lower()}"
        message = (f"{title}\n\nTrace: {trace_id}\nComponent: {failing_component}\n"
                   f"Verification run: {run_id} ({level})\nTest: {run.get('test_file') or 'none'}")
        # Commit with the remote's line endings (a Windows checkout may have CRLF where git stores LF).
        to_commit = {
            rel: (_normalise(text).replace("\n", "\r\n") if remote_crlf_map.get(rel) else _normalise(text))
            for rel, text in files.items()
        }
        commit = commit_files(client, owner, repo_name, to_commit, message)

    local_written: List[str] = []
    local_root = Path(run.get("repo_path") or LOCAL_REPO_PATH)
    all_local_match = all(
        (local_root / rel).exists()
        and _sha256((local_root / rel).read_text(encoding="utf-8", errors="replace")) == base_hashes[rel]
        for rel in code_targets
        if rel in base_hashes
    )
    if all_local_match:
        for rel, text in files.items():
            if rel == "pyproject.toml":
                continue  # built from the remote copy; the local one may have other edits
            dest = local_root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(text, encoding="utf-8", newline="")
            local_written.append(rel)
    else:
        notes.append(f"One or more local target files changed since verification; they were not overwritten. Pull {BRANCH}.")

    applied = {"commit_sha": commit["commit_sha"], "branch": BRANCH, "repo": f"{owner}/{repo_name}",
               "at": runs.now_iso(), "files": commit["files"]}
    runs.update_run(run_id, applied=applied)
    log.info("[%s] Run %s committed to %s/%s@%s as %s", _origin, run_id, owner, repo_name, BRANCH, commit["commit_sha"])
    return {
        "phase": "applied",
        "branch": BRANCH,
        "commit_sha": commit["commit_sha"],
        "target_file": target_file,
        "files": commit["files"],
        "local_files_written": local_written,
        "notes": notes,
        "trace_id": trace_id,
        "failing_component": failing_component,
        "verification_run_id": run_id,
        "verification_level": level,
        "pr_section": run_evidence_markdown(run),
    }


def get_pr_merge_info(target_repo: Optional[str], pr_number: int) -> Dict[str, Any]:
    """Reads merge state and head SHA for a GitHub pull request."""
    from app.core.config import DEFAULT_GITHUB_REPO, GITHUB_PAT
    from app.services.autofix.fix_agent_service import _split_repo

    if not GITHUB_PAT:
        raise MistralAPIError("GITHUB_PAT (or GITHUB_TOKEN) is not configured in .env.", origin="apply_service.get_pr_merge_info")
    owner, repo_name = _split_repo(target_repo or DEFAULT_GITHUB_REPO)
    with httpx.Client(timeout=20.0, headers=_headers(GITHUB_PAT)) as client:
        data = _check(client.get(f"{_API}/repos/{owner}/{repo_name}/pulls/{pr_number}"), f"read PR #{pr_number}")
    return {
        "repo": f"{owner}/{repo_name}",
        "pr_number": pr_number,
        "state": data.get("state"),
        "merged": bool(data.get("merged")),
        "merged_at": data.get("merged_at"),
        "head_sha": (data.get("head") or {}).get("sha"),
        "html_url": data.get("html_url"),
    }


def get_pr_ci_status(
    target_repo: Optional[str],
    *,
    ref: Optional[str] = None,
    pr_number: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Reads GitHub Check Runs and combined commit status for a PR or commit SHA.
    Returns {"status": "pending" | "success" | "failure" | "unknown", "sha": ..., "check_runs": [...], "statuses": [...]}.
    """
    from app.core.config import DEFAULT_GITHUB_REPO, GITHUB_PAT
    from app.services.autofix.fix_agent_service import _split_repo

    if not GITHUB_PAT:
        raise MistralAPIError("GITHUB_PAT (or GITHUB_TOKEN) is not configured in .env.", origin="apply_service.get_pr_ci_status")
    if not ref and pr_number is None:
        raise ValueError("Provide either ref (commit SHA/branch) or pr_number.")

    owner, repo_name = _split_repo(target_repo or DEFAULT_GITHUB_REPO)
    sha = (ref or "").strip()
    with httpx.Client(timeout=20.0, headers=_headers(GITHUB_PAT)) as client:
        if not sha and pr_number is not None:
            pr_data = _check(client.get(f"{_API}/repos/{owner}/{repo_name}/pulls/{pr_number}"), f"read PR #{pr_number}")
            sha = str((pr_data.get("head") or {}).get("sha") or "")
        if not sha:
            return {"repo": f"{owner}/{repo_name}", "pr_number": pr_number, "sha": "", "status": "unknown", "check_runs": [], "statuses": []}
        checks_resp = client.get(f"{_API}/repos/{owner}/{repo_name}/commits/{sha}/check-runs")
        status_resp = client.get(f"{_API}/repos/{owner}/{repo_name}/commits/{sha}/status")
        check_runs_raw = _check(checks_resp, f"read check-runs {sha[:7]}").get("check_runs", []) if checks_resp.status_code == 200 else []
        status_json = _check(status_resp, f"read status {sha[:7]}") if status_resp.status_code == 200 else {}

    check_runs = [
        {
            "name": cr.get("name"),
            "status": cr.get("status"),
            "conclusion": cr.get("conclusion"),
            "html_url": cr.get("html_url"),
        }
        for cr in check_runs_raw
        if isinstance(cr, dict)
    ]
    statuses = [
        {
            "context": st.get("context"),
            "state": st.get("state"),
            "target_url": st.get("target_url"),
        }
        for st in (status_json.get("statuses") or [])
        if isinstance(st, dict)
    ]

    fail_conclusions = {"failure", "timed_out", "cancelled", "action_required", "startup_failure"}
    overall = "unknown"
    if any((cr.get("conclusion") or "") in fail_conclusions for cr in check_runs) or any(
        st.get("state") in ("failure", "error") for st in statuses
    ):
        overall = "failure"
    elif any(cr.get("status") != "completed" for cr in check_runs) or any(st.get("state") == "pending" for st in statuses):
        overall = "pending"
    elif check_runs or statuses:
        overall = "success"

    return {
        "repo": f"{owner}/{repo_name}",
        "pr_number": pr_number,
        "sha": sha,
        "status": overall,
        "check_runs": check_runs,
        "statuses": statuses,
    }
