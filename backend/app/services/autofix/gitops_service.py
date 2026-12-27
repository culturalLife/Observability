"""
app/services/autofix/gitops_service.py
--------------------------------------
Auto-Fix orchestrator — thin coordinator over the pieces of the human-in-the-loop flow:

  propose_autofix()  Route A (agent ID): candidate instructions for the agent evaluator.
                     Route B (code): diagnosis + target + replay preview (fix_agent_service).
  verify_autofix()   Route B: pytest verification engine (services/autofix/verification).
                     Never commits; returns a stored run id.
  apply_autofix()    Human-approved: commits a verified run to dev (apply_service).
  generate_pr()      Opens the dev -> main pull request with each run's evidence.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import httpx

from app.core.config import DEFAULT_GITHUB_REPO, GITHUB_PAT
from app.integrations.mistral.agents_runtime import is_cloud_agent_id
from app.services.autofix.apply_service import apply_verified_run, run_evidence_markdown
from app.services.autofix.fix_agent_service import (
    create_pr_from_dev_to_main,
    get_fix_agent_status,
    propose_fix,
)
from app.services.autofix.verification import runs as verification_runs

log = logging.getLogger("mistral_obs.services.gitops")


def evidence_for_runs(run_ids: List[str]) -> List[str]:
    """One PR-body section per stored verification run (unknown ids are skipped)."""
    sections = []
    for run_id in run_ids:
        try:
            run = verification_runs.load_run(run_id)
        except (FileNotFoundError, ValueError):
            continue
        request = run.get("request") or {}
        title = request.get("failing_component") or run.get("function_name")
        root = f"**Root cause**: {request['root_cause']}\n\n" if request.get("root_cause") else ""
        sections.append(f"### `{title}` - `{run.get('target_file')}`\n\n{root}{run_evidence_markdown(run)}")
    return sections


class GitOpsService:
    """Orchestrates the HITL Auto-Fix pipeline via Codestral and direct GitOps."""

    def __init__(self) -> None:
        self.pat = GITHUB_PAT
        self.default_repo = DEFAULT_GITHUB_REPO or "culturalLife/fixAgentTesting"
        self.github_base_url = "https://api.github.com"

    def parse_repo(self, repo_str: Optional[str] = None) -> tuple[str, str]:
        """Parses 'owner/repo' into (owner, repo)."""
        target = repo_str.strip() if repo_str else self.default_repo
        target = target.replace("https://github.com/", "").strip("/")
        parts = target.split("/")
        if len(parts) >= 2:
            return parts[0], parts[1]
        raise ValueError(f"Invalid repository specification: '{target}'. Expected 'owner/repo'.")

    # ── Phase 1: Propose Fix ──────────────────────────────────────────────────

    def propose_autofix(
        self,
        trace_id: str,
        failing_component: str,
        anomaly_category: str,
        eval_summary: List[Dict[str, Any]],
        prerequisites: Optional[Dict[str, Any]] = None,
        target_repo: Optional[str] = None,
        custom_file_path: Optional[str] = None,
        target_agent_id: Optional[str] = None,
        custom_function: Optional[str] = None,
        source: str = "scan",
    ) -> dict[str, Any]:
        """
        Phase 1: Dual-track fix proposal.

        ROUTE A (target_agent_id is a '/v2/agents' UUID):
          Recommendation-only agent instruction flow — proposes candidate instructions
          for offline metric-matrix evaluation without updating live agents via API.

        ROUTE B (no target_agent_id):
          Local Python code fix — reads source file from LOCAL_REPO_PATH,
          synthesizes patch with Codestral, returns before/after diff.
        """
        # ROUTE A: Cloud Agent — update instructions/tools directly
        if is_cloud_agent_id(target_agent_id):
            log.info("[GitOps] Route A: Agent fix for %s (agent_id=%s)", failing_component, target_agent_id)
            return self._propose_agent_fix(
                agent_id=target_agent_id,
                failing_component=failing_component,
                anomaly_category=anomaly_category,
                eval_summary=eval_summary,
                prerequisites=prerequisites,
                trace_id=trace_id,
                source=source,
            )

        # ROUTE B: Local code fix via Codestral
        log.info("[GitOps] Route B: Local code fix for %s", failing_component)
        return propose_fix(
            trace_id=trace_id,
            failing_component=failing_component,
            anomaly_category=anomaly_category,
            eval_summary=eval_summary,
            target_repo=target_repo or self.default_repo,
            custom_file_path=custom_file_path,
            custom_function=custom_function,
            prerequisites=prerequisites,
        )

    def _propose_agent_fix(
        self,
        agent_id: str,
        failing_component: str,
        anomaly_category: str,
        eval_summary: List[Dict[str, Any]],
        prerequisites: Optional[Dict[str, Any]] = None,
        trace_id: Optional[str] = None,
        source: str = "scan",
    ) -> dict[str, Any]:
        """
        Route A (recommendation-only): generates candidate instruction sets via the
        agent instruction evaluator and returns them for offline evaluation and recommendation.
        Nothing is uploaded remotely.
        """
        _origin = "gitops_service._propose_agent_fix"
        try:
            from app.services.autofix.agent_instruction_eval.orchestrator import propose as propose_agent_fix

            record = propose_agent_fix(
                trace_id=trace_id or "",
                agent_id=agent_id,
                failing_component=failing_component,
                anomaly_category=anomaly_category,
                eval_summary=eval_summary,
                prerequisites=prerequisites,
                source=source,
            )
            candidates = [v for v in record["variants"] if v["id"] != "original"]
            first = candidates[0] if candidates else {"instructions": "", "diff": "", "rationale": ""}
            return {
                "phase": "proposal",
                "agent_fix_id": record["id"],
                "root_cause": record["root_cause"],
                "patch_type": "PROMPT_INSTRUCTION_FIX",
                "target_file": f"agent:{agent_id}",
                "target_agent_id": agent_id,
                "target_agent_name": record["agent_name"],
                "agent_version": record["base_version"],
                "initial_agent_version": record["base_version"],
                "agent_model": record["agent_model"],
                "code_fix": {
                    "before": record["original_instructions"],
                    "after": first["instructions"],
                    "diff": first["diff"],
                    "description": first["rationale"] or f"{len(candidates)} candidate instruction set(s) to evaluate",
                },
                "variants": record["variants"],
                "original_instructions": record["original_instructions"],
                "agent_update_applied": False,
                "failing_component": failing_component,
                "anomaly_category": anomaly_category,
                "pr_title": f"fix({failing_component}): agent instruction update",
                "pr_summary": first["rationale"],
            }

        except Exception as exc:
            log.error("[%s] Agent fix proposal failed for %s: %s", _origin, agent_id, exc)
            return {
                "phase": "proposal",
                "error": f"Agent fix proposal failed: {exc}",
                "target_agent_id": agent_id,
                "failing_component": failing_component,
                "code_fix": {"before": "", "after": "", "description": f"Error: {exc}"},
                "patch_type": "PROMPT_INSTRUCTION_FIX",
                "pr_title": f"fix({failing_component}): agent config update",
                "pr_summary": str(exc),
            }

    # ── Verify (Route B) ──────────────────────────────────────────────────────

    def verify_autofix(
        self,
        *,
        target_file: str,
        failing_component: str,
        trace_id: str = "",
        root_cause: str = "",
        actionable_fix: str = "",
        anomaly_category: str = "",
        patch_type: str = "CODE_LOGIC_FIX",
        callable_metadata: Optional[Dict[str, Any]] = None,
        custom_repo_path: Optional[str] = None,
        target_repo: Optional[str] = None,
        check_remote_base: Optional[bool] = None,
        allow_multi_target: bool = False,
        allowed_targets: Optional[List[Dict[str, str]]] = None,
        stack_on_run_id: Optional[str] = None,
        event_callback: Optional[Any] = None,
    ) -> dict[str, Any]:
        """
        Runs the pytest verification engine for a proposed code fix: reproduce the trace's
        failure with a test, let the fixer patch the target function, check every gate.
        Never commits; the result carries the stored run id that apply needs.
        """
        from app.services.autofix.verification import VerifyRequest, run_verification

        return run_verification(
            VerifyRequest(
                target_file=target_file,
                failing_component=failing_component,
                trace_id=trace_id,
                root_cause=root_cause,
                actionable_fix=actionable_fix,
                anomaly_category=anomaly_category,
                patch_type=patch_type,
                callable_metadata=callable_metadata,
                custom_repo_path=custom_repo_path,
                target_repo=target_repo or self.default_repo,
                check_remote_base=check_remote_base,
                allow_multi_target=allow_multi_target,
                allowed_targets=list(allowed_targets or []),
                stack_on_run_id=stack_on_run_id,
            ),
            event_callback=event_callback,
        )

    # ── Apply (human-approved) ────────────────────────────────────────────────

    def apply_autofix(
        self,
        *,
        trace_id: str,
        failing_component: str,
        verification_run_id: str,
        target_repo: Optional[str] = None,
        reviewed_unverified: bool = False,
        proposal: Optional[Dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Commits a verified run (fix + regression test + fixture) to dev in one commit."""
        return apply_verified_run(
            verification_run_id,
            trace_id=trace_id,
            failing_component=failing_component,
            target_repo=target_repo or self.default_repo,
            reviewed_unverified=reviewed_unverified,
            commit_title=(proposal or {}).get("pr_title"),
        )

    def apply_bulk_autofix(
        self,
        fixes: List[Dict[str, Any]],
        target_repo: Optional[str] = None,
        pr_title: Optional[str] = None,
    ) -> dict[str, Any]:
        """
        Commits several verified runs to dev in the given order (a fix verified on top of
        another must come after it), then opens ONE dev -> main PR with every fix's evidence.
        One fix: commit only, like apply_autofix.
        """
        if not fixes:
            raise ValueError("apply_bulk_autofix() called with an empty fixes list.")
        repo = target_repo or self.default_repo

        def _apply(fix: Dict[str, Any]) -> Dict[str, Any]:
            return self.apply_autofix(
                trace_id=fix["trace_id"], failing_component=fix["failing_component"],
                verification_run_id=fix["verification_run_id"], target_repo=repo,
                reviewed_unverified=bool(fix.get("reviewed_unverified")), proposal=fix.get("proposal"),
            )

        if len(fixes) == 1:
            return _apply(fixes[0])

        commits: List[Dict[str, Any]] = []
        for i, fix in enumerate(fixes, start=1):
            try:
                result = _apply(fix)
                commits.append(result)
                log.info("[GitOps/bulk] Fix %d/%d committed - %s (%s)", i, len(fixes),
                         fix["failing_component"], str(result.get("commit_sha", "?"))[:7])
            except Exception as exc:
                log.error("[GitOps/bulk] Fix %d/%d not committed (%s): %s", i, len(fixes), fix["failing_component"], exc)
                commits.append({"error": str(exc), "failing_component": fix["failing_component"],
                                "verification_run_id": fix.get("verification_run_id")})

        committed = [c for c in commits if "error" not in c]
        out: Dict[str, Any] = {
            "phase": "bulk_applied",
            "commits": commits,
            "fixes_total": len(fixes),
            "fixes_committed": len(committed),
            "fixes_failed": len(commits) - len(committed),
        }
        if not committed:
            return out
        body = (
            "## Auto-Fix: bulk remediation\n\n"
            f"{len(committed)} of {len(fixes)} verified fix(es) committed to `dev`. Each fix ships with a "
            "regression test under `tests/autofix/`.\n\n"
            + "\n\n---\n\n".join(evidence_for_runs([c["verification_run_id"] for c in committed]))
            + "\n\n---\n\n**CI Check:** Wait for repository CI checks to pass before merging (`GET /api/gitops/pr-status`)."
        )
        try:
            out.update(create_pr_from_dev_to_main(
                target_repo=repo,
                pr_title=pr_title or f"fix: Auto-Fix bulk remediation ({len(committed)} fixes)",
                pr_body=body,
            ))
        except Exception as pr_exc:
            log.error("[GitOps/bulk] PR creation failed: %s", pr_exc)
            out["pr_error"] = str(pr_exc)
        return out

    def generate_pr(
        self,
        target_repo: Optional[str] = None,
        pr_title: str = "Automated PR from dev to main",
        pr_body: str = "This PR was automatically generated.",
        verification_run_ids: Optional[List[str]] = None,
    ) -> dict[str, Any]:
        """Opens the dev -> main PR; each listed run's verification evidence is appended."""
        sections = evidence_for_runs(verification_run_ids or [])
        if sections:
            pr_body = (
                pr_body.rstrip()
                + "\n\n## Verification\n\n"
                + "\n\n---\n\n".join(sections)
                + "\n\n---\n\n**CI Check:** Wait for repository CI checks to pass before merging (`GET /api/gitops/pr-status`)."
            )
        return create_pr_from_dev_to_main(
            target_repo=target_repo or self.default_repo,
            pr_title=pr_title,
            pr_body=pr_body,
        )

    # ── Status ────────────────────────────────────────────────────────────────

    def get_status(self) -> dict[str, Any]:
        """Returns Fix Agent and GitOps service configuration and readiness status."""
        agent_status = get_fix_agent_status()
        owner, repo = "", ""
        repo_accessible = False
        default_branch = ""
        error_msg = None

        if self.pat and self.default_repo:
            try:
                owner, repo = self.parse_repo(self.default_repo)
                headers = {
                    "Authorization": f"Bearer {self.pat}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                }
                with httpx.Client(timeout=10.0) as client:
                    res = client.get(f"{self.github_base_url}/repos/{owner}/{repo}", headers=headers)
                    if res.status_code == 200:
                        repo_accessible = True
                        default_branch = res.json().get("default_branch", "main")
                    else:
                        error_msg = f"GitHub API responded {res.status_code}: {res.text[:120]}"
            except Exception as exc:
                error_msg = str(exc)

        return {
            "status": "ready" if (repo_accessible and agent_status.get("status") == "ready") else "partial",
            "pat_configured": bool(self.pat),
            "target_repo": self.default_repo,
            "repo_owner": owner,
            "repo_name": repo,
            "repo_accessible": repo_accessible,
            "default_branch": default_branch,
            "fix_agent": agent_status,
            "error": error_msg,
        }


# ── Singleton ─────────────────────────────────────────────────────────────────
_gitops_service: Optional[GitOpsService] = None


def get_gitops_service() -> GitOpsService:
    global _gitops_service
    if _gitops_service is None:
        _gitops_service = GitOpsService()
    return _gitops_service
