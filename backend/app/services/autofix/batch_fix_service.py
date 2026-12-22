"""
app/services/autofix/batch_fix_service.py
------------------------------------------
Batch diagnosis for several errors of a workflow run (POST /gitops/batch-propose).

  1. group_errors_by_file(): resolves each error to its target file (errors are numbered by
     their position in the request: error_index 1..N, kept through every later step).
  2. chunk_file_groups(): splits each file's errors into sub-batches of AUTOFIX_BATCH_SIZE.
  3. propose_fix_batch(): one BatchRemediationAgent conversation per sub-batch; returns one
     proposal per error in the same shape as a single propose-fix proposal.

Tests are not generated here. Each proposal is verified on its own by the pytest engine
(services/autofix/verification), and applied with apply-fix / bulk-apply-fix.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Union

from app.core.config import AUTOFIX_BATCH_SIZE, DEFAULT_GITHUB_REPO, LOCAL_REPO_PATH
from app.integrations.mistral.agents_runtime import is_cloud_agent_id
from app.schemas.gitops import BatchErrorSpec
from app.services.autofix.codestral_service import BatchRemediationAgent
from app.services.autofix.local_code_reader import find_file

log = logging.getLogger("mistral_obs.services.batch_fix")


def _to_error_dict(err: Union[BatchErrorSpec, Dict[str, Any]], index: int) -> Dict[str, Any]:
    """
    Normalizes a BatchErrorSpec or dict. An `error_index` already on the dict (set by
    group_errors_by_file) wins, so errors keep their request position through chunking.
    """
    if hasattr(err, "model_dump"):
        data = err.model_dump()
    elif isinstance(err, dict):
        data = dict(err)
    else:
        data = dict(getattr(err, "__dict__", {}))

    data["error_index"] = int(data.get("error_index") or index)
    data.setdefault("anomaly_category", "OTHER")
    data.setdefault("eval_summary", [])
    data.setdefault("prerequisites", {})
    return data


def group_errors_by_file(
    errors: List[Union[BatchErrorSpec, Dict[str, Any]]],
    default_file: Optional[str] = None,
    repo_path: Optional[str] = None,
) -> Dict[str, List[Dict[str, Any]]]:
    """Groups errors by resolved target file. Each error gets error_index = request position."""
    _origin = "batch_fix_service.group_errors_by_file"
    active_repo = repo_path or LOCAL_REPO_PATH
    groups: Dict[str, List[Dict[str, Any]]] = {}

    for idx, raw_err in enumerate(errors, start=1):
        err_dict = _to_error_dict(raw_err, idx)
        err_dict["error_index"] = idx
        failing_comp = err_dict.get("failing_component", "")
        custom_fp = err_dict.get("custom_file_path")
        target_agent = err_dict.get("target_agent_id")

        if custom_fp and custom_fp.strip():
            resolved_file = custom_fp.strip()
            callable_meta: Dict[str, Any] = {}
        elif is_cloud_agent_id(target_agent):
            resolved_file = f"cloud_agent://{target_agent}"
            callable_meta = {"agent_id": target_agent}
        else:
            try:
                resolved_file, callable_meta = find_file(span_name=failing_comp, repo_path=active_repo)
            except Exception as find_err:
                log.info("[%s] No target found for %s: %s", _origin, failing_comp, find_err)
                resolved_file = default_file or ""
                callable_meta = {}
                err_dict["target_error"] = str(find_err)

        err_dict["target_file"] = resolved_file
        err_dict["callable_metadata"] = callable_meta
        groups.setdefault(resolved_file, []).append(err_dict)

    log.info("[%s] Grouped %d errors into %d file buckets", _origin, len(errors), len(groups))
    return groups


def chunk_file_groups(
    file_groups: Dict[str, List[Dict[str, Any]]],
    batch_size: Optional[int] = None,
) -> Dict[str, List[List[Dict[str, Any]]]]:
    """{file: [[err, ...], ...]}: each file's errors in sub-batches of at most batch_size."""
    limit = batch_size or AUTOFIX_BATCH_SIZE
    return {
        file_path: [file_errors[i: i + limit] for i in range(0, len(file_errors), limit)]
        for file_path, file_errors in file_groups.items()
    }


def propose_fix_batch(
    errors: List[Union[BatchErrorSpec, Dict[str, Any]]],
    target_repo: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Diagnoses a sub-batch of errors in one BatchRemediationAgent conversation and returns one
    proposal per error (same shape as propose-fix, error_index preserved).
    """
    _origin = "batch_fix_service.propose_fix_batch"
    if not errors:
        return []

    normalized = [_to_error_dict(err, idx + 1) for idx, err in enumerate(errors)]
    diag_bundle = BatchRemediationAgent().diagnose_batch(normalized)
    diagnoses = [d for d in diag_bundle.get("batch_diagnoses", []) if isinstance(d, dict)]
    by_index: Dict[int, Dict[str, Any]] = {}
    for d in diagnoses:
        try:
            by_index[int(d.get("error_index"))] = d
        except (TypeError, ValueError):
            continue

    proposals: List[Dict[str, Any]] = []
    for pos, err in enumerate(normalized):
        idx = err["error_index"]
        # The agent echoes each error's index; fall back to position for agents that renumber.
        diag = by_index.get(idx) or (diagnoses[pos] if pos < len(diagnoses) else {})
        rec = diag.get("recommended_fix") if isinstance(diag.get("recommended_fix"), dict) else {}
        comp = err.get("failing_component", "unknown_component")
        verbal_diag = diag.get("root_cause") or f"Anomaly detected in {comp}."
        verbal_fix = rec.get("summary") or diag.get("remediation_recommendation") or f"Fix for {comp}"
        target_file = err.get("target_file") or ""

        proposals.append({
            "phase": "proposal",
            "trace_id": err.get("trace_id", ""),
            "failing_component": comp,
            "anomaly_category": err.get("anomaly_category", "OTHER"),
            "target_file": target_file,
            "target_repo": target_repo or DEFAULT_GITHUB_REPO,
            "root_cause": verbal_diag,
            "verbal_diagnosis": verbal_diag,
            "remediation_recommendation": verbal_fix,
            "verbal_fix": verbal_fix,
            "patch_type": diag.get("patch_type", "CODE_LOGIC_FIX"),
            "pr_title": f"fix({comp}): {verbal_fix[:50]}",
            "pr_summary": (
                f"## Auto-Fix (batch)\n\n"
                f"- **Component**: `{comp}`\n"
                f"- **Target File**: `{target_file}`\n"
                f"- **Diagnosis**: {verbal_diag}\n"
                f"- **Fix**: {verbal_fix}\n"
                f"- **Rationale**: {rec.get('rationale', 'N/A')}\n"
            ),
            "code_fix": {"before": "", "after": "", "description": verbal_fix},
            "callable_metadata": err.get("callable_metadata") or {},
            "preventative_measures": diag.get("preventative_measures", []),
            "target_agent_id": err.get("target_agent_id"),
            "target_error": err.get("target_error"),
            "error_index": idx,
        })

    log.info("[%s] Generated %d proposals", _origin, len(proposals))
    return proposals
