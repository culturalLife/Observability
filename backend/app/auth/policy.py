"""
app/auth/policy.py
------------------
Which permission each API route needs. One table, so the rules can be read in one place.

  * GET routes need READ, unless they are listed below.
  * Every other route must be listed. A route that is not listed is open to the administrator
    only, so a forgotten entry never opens a route by mistake.

Paths are the route templates without the /api prefix. tests/test_auth.py fails when a route is
missing here or an entry matches no route.
"""

from __future__ import annotations

from typing import Dict, Optional, Tuple

from app.auth.permissions import Permission as P

POLICY: Dict[Tuple[str, str], P] = {
    # Searches that use POST for their filters
    ("POST", "/events/search"): P.READ,
    ("POST", "/v1/observability/chat-completion-events/search"): P.READ,
    # Judges and scans (each one costs model calls)
    ("POST", "/evaluations/batch"): P.EVALUATE,
    ("POST", "/traces/{trace_id}/eval"): P.EVALUATE,
    ("POST", "/workflows/{execution_id}/eval"): P.EVALUATE,
    ("POST", "/judges/{judge_id}/eval"): P.EVALUATE,
    ("POST", "/clusters/refresh"): P.EVALUATE,
    # Judge setup
    ("POST", "/judges"): P.JUDGES_MANAGE,
    ("DELETE", "/judges/{judge_id}"): P.JUDGES_MANAGE,
    ("POST", "/judges/credentials"): P.JUDGES_MANAGE,
    ("POST", "/judges/providers/test"): P.JUDGES_MANAGE,
    # Annotations
    ("PUT", "/annotations"): P.ANNOTATE,
    ("POST", "/annotations/{annotation_id}/recheck"): P.ANNOTATE,
    ("DELETE", "/annotations/{annotation_id}"): P.ANNOTATE,
    # Datasets
    ("POST", "/datasets"): P.DATASETS_WRITE,
    ("PATCH", "/datasets/{dataset_id}"): P.DATASETS_WRITE,
    ("DELETE", "/datasets/{dataset_id}"): P.DATASETS_WRITE,
    ("POST", "/datasets/{dataset_id}/records"): P.DATASETS_WRITE,
    ("POST", "/datasets/{dataset_id}/export"): P.READ,
    # Auto-Fix: propose and verify
    ("POST", "/gitops/propose-fix"): P.AUTOFIX_RUN,
    ("POST", "/gitops/batch-propose"): P.AUTOFIX_RUN,
    ("POST", "/gitops/verify-fix"): P.AUTOFIX_RUN,
    ("POST", "/gitops/verify-fix-stream"): P.AUTOFIX_RUN,
    ("POST", "/tokens/auto-fix"): P.AUTOFIX_RUN,
    ("POST", "/tokens/traces/{trace_id}/auto-fix"): P.AUTOFIX_RUN,
    ("POST", "/clusters/auto-fix"): P.AUTOFIX_RUN,
    ("POST", "/agent-fix/propose"): P.AUTOFIX_RUN,
    ("POST", "/agent-fix/{fix_id}/evaluate"): P.AUTOFIX_RUN,
    ("POST", "/agent-fix/{fix_id}/tools/draft"): P.AUTOFIX_RUN,
    ("POST", "/agent-fix/{fix_id}/tools/check"): P.AUTOFIX_RUN,
    ("POST", "/autofix/history/dismiss"): P.AUTOFIX_RUN,
    ("POST", "/autofix/history/check-prod"): P.AUTOFIX_RUN,
    # Auto-Fix: change the repository or a live agent, or decide which of its code the sandbox runs
    ("PUT", "/agent-fix/{fix_id}/tools"): P.AUTOFIX_APPROVE,
    ("POST", "/gitops/apply-fix"): P.AUTOFIX_APPROVE,
    ("POST", "/gitops/bulk-apply-fix"): P.AUTOFIX_APPROVE,
    ("POST", "/gitops/generate-pr"): P.AUTOFIX_APPROVE,
    ("POST", "/agent-fix/{fix_id}/apply"): P.AUTOFIX_APPROVE,
    ("POST", "/agent-fix/{fix_id}/rollback"): P.AUTOFIX_APPROVE,
    ("DELETE", "/autofix/history/{record_id}"): P.HISTORY_DELETE,
}


def required_permission(method: str, path: str) -> Optional[P]:
    """The permission a route needs, or None when only the administrator may use it."""
    listed = POLICY.get((method.upper(), path))
    if listed:
        return listed
    return P.READ if method.upper() in ("GET", "HEAD") else None
