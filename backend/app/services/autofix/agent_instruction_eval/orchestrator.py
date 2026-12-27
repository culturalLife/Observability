"""
app/services/autofix/agent_instruction_eval/orchestrator.py
------------------------------------------------------------
Route A of Auto-Fix (recommendation-only): evaluate candidate instruction sets on evidence
and recommend the winning instructions without mutating the live agent via API.

  propose()   fetch agent config, diagnose, generate candidates A and B, store the record
  evaluate()  run every variant on test cases, score the metric matrix, decide, and store
              the recommended instruction set + diff for human adoption
  apply()     deprecated (returns RecommendationOnlyError — live API uploads are disabled)
  rollback()  deprecated (returns RecommendationOnlyError — live API rollbacks are disabled)

Progress is reported through `event_callback` as dicts with a "type" key:
step, cases, variants, run, matrix, decision, recommended, done.
"""

from __future__ import annotations

import copy
import hashlib
import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence

from app.core.config import (
    AGENT_EVAL_AUTO_APPLY_MARGIN,
    AGENT_EVAL_DEFAULT_GROUPS,
    AGENT_EVAL_FAILING_RUNS,
    AGENT_EVAL_HISTORICAL_CASES,
    AGENT_EVAL_JUDGE_MODE,
    AGENT_EVAL_JUDGE_MODEL,
    AGENT_EVAL_MAX_CASES,
    AGENT_EVAL_MAX_CONCURRENCY,
    AGENT_EVAL_MAX_METRIC_DROP,
    AGENT_EVAL_SYNTHETIC_CASES,
)
from app.integrations.mistral.agents import fetch_agent_config
from app.integrations.mistral.agents_runtime import is_cloud_agent_id
from app.repositories import agent_fix_repository as store
from app.services.autofix import fix_history
from app.services.autofix.agent_instruction_eval import metrics as M
from app.services.autofix.agent_instruction_eval.candidates import make_variant, tool_names
from app.services.autofix.agent_instruction_eval.runner import run_variant_once
from app.services.autofix.agent_instruction_eval.scoring import BASELINE_ID, build_matrix, decide
from app.services.autofix.agent_instruction_eval.test_cases import (
    TestCase,
    assemble_case_set,
    build_real_cases,
    generate_synthetic_cases,
)

log = logging.getLogger("mistral_obs.services.agent_eval.orchestrator")

EventCallback = Optional[Callable[[Dict[str, Any]], None]]
MODES = ("matrix", "dspy")


class AgentFixNotFoundError(LookupError):
    pass


class VersionConflictError(RuntimeError):
    """The live agent version differs from the one this operation expects."""


class RecommendationOnlyError(ValueError):
    """Raised when live Route A API mutation/rollback is invoked (Route A only recommends instructions)."""


def _emit(cb: EventCallback, event: Dict[str, Any]) -> None:
    if cb:
        try:
            cb(event)
        except Exception as exc:
            log.debug("event callback failed: %s", exc)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _load(record_id: str) -> Dict[str, Any]:
    record = store.get_record(record_id)
    if not record:
        raise AgentFixNotFoundError(f"Agent fix '{record_id}' not found")
    return record


def _root_cause_from(prerequisites: Optional[Dict[str, Any]]) -> str:
    diag = (prerequisites or {}).get("diagnosis")
    if isinstance(diag, dict):
        return str(diag.get("root_cause") or diag.get("summary") or "")
    return str(diag or "")


def metric_catalog() -> Dict[str, Any]:
    """Groups, metrics and gates for the UI, with the default group selection."""
    return {
        "groups": list(M.GROUPS),
        "default_groups": M.normalize_groups(AGENT_EVAL_DEFAULT_GROUPS),
        "metrics": [
            {"key": m.key, "label": m.label, "group": m.group, "weight": m.weight,
             "source": m.source, "description": m.description}
            for m in M.METRICS
        ],
        "gates": [{"key": g.key, "label": g.label, "group": g.group, "description": g.description} for g in M.GATES],
        "auto_apply_margin": AGENT_EVAL_AUTO_APPLY_MARGIN,
        "max_metric_drop": AGENT_EVAL_MAX_METRIC_DROP,
        "judge_mode": AGENT_EVAL_JUDGE_MODE,
    }


# ── Propose ───────────────────────────────────────────────────────────────────

def propose(
    trace_id: str,
    agent_id: str,
    failing_component: str,
    anomaly_category: str = "OTHER",
    eval_summary: Optional[List[Dict[str, Any]]] = None,
    prerequisites: Optional[Dict[str, Any]] = None,
    source: str = "scan",
) -> Dict[str, Any]:
    """Fetches the agent, settles the diagnosis, extracts real inputs and generates candidates."""
    if not is_cloud_agent_id(agent_id):
        raise ValueError(f"'{agent_id}' is not a Mistral agent id (expected a '/v2/agents' UUID).")
    from app.services.autofix.agent_instruction_eval.candidates import generate_candidates

    agent_config = fetch_agent_config(agent_id)
    eval_summary = eval_summary or []

    root_cause = _root_cause_from(prerequisites)
    if not root_cause:
        from app.services.autofix.codestral_service import synthesize_agent_remediation
        remediation = synthesize_agent_remediation(
            failing_component=failing_component,
            anomaly_category=anomaly_category,
            eval_summary=eval_summary,
            prerequisites=prerequisites or {},
            agent_config=agent_config,
        )
        root_cause = str(remediation.get("root_cause") or "")

    real_cases = build_real_cases(
        agent_config, failing_component, trace_id, prerequisites,
        max_historical=AGENT_EVAL_HISTORICAL_CASES, failing_runs=AGENT_EVAL_FAILING_RUNS,
    )
    variants = generate_candidates(
        agent_config=agent_config,
        failing_component=failing_component,
        anomaly_category=anomaly_category,
        eval_summary=eval_summary,
        root_cause=root_cause,
        real_inputs=[{"inputs": {"conversation_message": c.message}} for c in real_cases],
        trace_id=trace_id,
        prerequisites=prerequisites,
    )

    record = store.create_record({
        "status": "proposed",
        "trace_id": trace_id,
        "agent_id": agent_id,
        "agent_name": agent_config.get("name") or failing_component,
        "agent_model": agent_config.get("model"),
        "base_version": agent_config.get("version"),
        "has_handoffs": bool(agent_config.get("handoffs")),
        "tool_names": tool_names(agent_config),
        "failing_component": failing_component,
        "anomaly_category": anomaly_category,
        "eval_summary": eval_summary,
        "root_cause": root_cause,
        "original_instructions": str(agent_config.get("instructions") or "").strip(),
        "variants": variants,
        "real_cases": [c.to_dict() for c in real_cases],
        "evaluation": None,
        "applied": None,
        "rolled_back": None,
    })

    entry = fix_history.record_agent_proposal(record, source=source)
    if entry:
        record = store.update_record(record["id"], {"history_entry_id": entry["id"]}) or record
    return record


# ── Evaluate ──────────────────────────────────────────────────────────────────

def _apply_overrides(
    variants: List[Dict[str, Any]], overrides: Optional[Dict[str, str]], record: Dict[str, Any]
) -> List[Dict[str, Any]]:
    """Replaces a variant's text with a reviewer's edit; the original is never overridden."""
    out = copy.deepcopy(variants)
    for v in out:
        text = (overrides or {}).get(v["id"])
        if v["id"] == BASELINE_ID or not text or not text.strip() or text.strip() == v["instructions"]:
            continue
        edited = make_variant(
            v["id"], v["label"], v.get("strategy", ""), text.strip(), v.get("rationale", ""),
            record["original_instructions"], record["agent_name"], record.get("tool_names") or [],
        )
        edited["edited"] = True
        v.update(edited)
    return out


def _score_run(
    run: Dict[str, Any],
    case: TestCase,
    ctx: Dict[str, Any],
) -> Dict[str, Any]:
    """Adds metric scores, the G1 defect check (failing input and defect probes), PII findings and tool-contract errors."""
    run["case_source"] = case.source
    run["scores"] = {}
    run["defect_resolved"] = None
    run["defect_analysis"] = ""
    run["tool_contract_errors"] = M.tool_contract_errors(run)
    run["pii"] = M.pii_findings(run.get("text") or "", case.message) if ctx["safety"] else []
    if run.get("error"):
        return run

    transcript = M.format_transcript(case.message, run, ctx["original"], ctx["agent_config"])
    if ctx["judge_mode"] == "per_judge":
        run["scores"] = M.score_run_per_judge(
            transcript, ctx["metrics"], ctx["safety"], ctx["judges_by_name"], AGENT_EVAL_JUDGE_MODEL,
            root_cause=ctx["root_cause"],
        )
    else:
        run["scores"] = M.score_run_combined(
            transcript, ctx["metrics"], ctx["safety"], AGENT_EVAL_JUDGE_MODEL, root_cause=ctx["root_cause"]
        )

    if case.probes_defect:
        # The flagging judge grades the real failing input; probes are checked against the root cause
        judge = ctx["inciting_judge"] if case.source == "failing" else None
        passed, analysis = M.check_defect_resolved(transcript, judge, ctx["root_cause"], AGENT_EVAL_JUDGE_MODEL)
        run["defect_resolved"], run["defect_analysis"] = passed, analysis
    return run


def _run_summary(run: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "variant_id": run["variant_id"],
        "case_id": run["case_id"],
        "run_index": run["run_index"],
        "error": run.get("error"),
        "defect_resolved": run.get("defect_resolved"),
        "tool_calls": [c.get("name") for c in run.get("tool_calls") or []],
        "scores": {k: v.get("score") for k, v in (run.get("scores") or {}).items()},
    }


def evaluate(
    record_id: str,
    mode: str = "matrix",
    metric_groups: Optional[Sequence[str]] = None,
    variant_overrides: Optional[Dict[str, str]] = None,
    event_callback: EventCallback = None,
) -> Dict[str, Any]:
    """Runs the metric matrix (optionally after a DSPy search) and applies the decision."""
    if mode not in MODES:
        raise ValueError(f"Unknown mode '{mode}'. Valid: {', '.join(MODES)}")
    record = _load(record_id)
    groups = M.normalize_groups(metric_groups or AGENT_EVAL_DEFAULT_GROUPS)
    started = time.time()
    store.update_record(record_id, {"status": "evaluating"})

    try:
        _emit(event_callback, {"type": "step", "step": "agent", "detail": f"Fetching live config for {record['agent_name']}"})
        agent_config = fetch_agent_config(record["agent_id"])
        live_version = agent_config.get("version")
        original = record["original_instructions"]
        variants = _apply_overrides(record["variants"], variant_overrides, record)

        _emit(event_callback, {"type": "step", "step": "cases", "detail": "Building test cases (real + synthetic)"})
        real_cases = [TestCase.from_dict(c) for c in record.get("real_cases") or []]
        synthetic = generate_synthetic_cases(agent_config, real_cases, AGENT_EVAL_SYNTHETIC_CASES, record["root_cause"])
        cases = assemble_case_set(real_cases, synthetic, AGENT_EVAL_MAX_CASES)
        _emit(event_callback, {"type": "cases", "cases": [
            {"case_id": c.case_id, "source": c.source, "runs": c.runs, "description": c.description,
             "kind": c.kind, "is_placeholder": c.is_placeholder, "replay_tools": sorted(c.recorded_tool_outputs)}
            for c in cases
        ]})

        selected_metrics, gates, not_applicable = M.select_metrics(groups, agent_config)

        dspy_info: Optional[Dict[str, Any]] = None
        if mode == "dspy":
            _emit(event_callback, {"type": "step", "step": "dspy", "detail": "Optimizing instructions with DSPy"})
            from app.services.autofix.agent_instruction_eval.dspy_optimizer import optimize_instructions
            optimized = optimize_instructions(
                agent_config=agent_config,
                seed_variants=variants,
                cases=cases,
                metrics=selected_metrics,
                root_cause=record["root_cause"],
                event_callback=event_callback,
            )
            dspy_info = optimized
            text_d = (optimized.get("instructions") or "").strip()
            if text_d and all(v["instructions"] != text_d for v in variants):
                variants.append(make_variant(
                    "D", "DSPy", "DSPy optimized", text_d, optimized.get("rationale", ""),
                    original, record["agent_name"], record.get("tool_names") or [],
                ))

        _emit(event_callback, {"type": "variants", "variants": [
            {"id": v["id"], "label": v["label"], "strategy": v.get("strategy"), "edited": v.get("edited", False)}
            for v in variants
        ]})

        judges: List[Dict[str, Any]] = []
        try:
            from app.services.evaluation.judge_service import get_judges_list
            judges = get_judges_list().get("judges", [])
        except Exception as exc:
            log.warning("[agent_fix] Could not list workspace judges: %s", exc)
        inciting_judge = M.find_inciting_judge(record.get("eval_summary"), judges)

        ctx = {
            "original": original,
            "agent_config": agent_config,
            "metrics": selected_metrics,
            "safety": "safety" in groups,
            "judge_mode": AGENT_EVAL_JUDGE_MODE,
            "judges_by_name": {j.get("name"): j for j in judges if j.get("name")},
            "inciting_judge": inciting_judge,
            "root_cause": record["root_cause"],
        }

        # Gate G6 is decided from the instruction text alone
        _emit(event_callback, {"type": "step", "step": "rules", "detail": "Checking each candidate keeps the original rules"})
        static_gates: Dict[str, Dict[str, Dict[str, Any]]] = {}
        with ThreadPoolExecutor(max_workers=max(1, AGENT_EVAL_MAX_CONCURRENCY)) as pool:
            futures = {
                pool.submit(M.check_rule_preservation, original, v["instructions"], record["root_cause"], AGENT_EVAL_JUDGE_MODEL): v["id"]
                for v in variants if v["id"] != BASELINE_ID
            }
            for fut in as_completed(futures):
                vid = futures[fut]
                try:
                    passed, dropped, analysis = fut.result()
                    detail = analysis if not dropped else f"Dropped: {'; '.join(dropped)}"
                except Exception as exc:
                    passed, detail = None, f"Rule check failed: {exc}"
                static_gates[vid] = {"rule_preservation": {"passed": passed, "detail": detail}}

        jobs = [(v, c, i) for v in variants for c in cases for i in range(c.runs)]
        _emit(event_callback, {"type": "step", "step": "runs",
                               "detail": f"Running {len(variants)} variants × {len(cases)} cases ({len(jobs)} runs)"})

        scored_runs: List[Dict[str, Any]] = []

        def _job(v: Dict[str, Any], c: TestCase, i: int) -> Dict[str, Any]:
            result = run_variant_once(
                agent_config, v["instructions"], c.message,
                variant_id=v["id"], case_id=c.case_id, run_index=i,
                recorded_tool_outputs=c.recorded_tool_outputs,
            )
            return _score_run(result.to_dict(), c, ctx)

        with ThreadPoolExecutor(max_workers=max(1, AGENT_EVAL_MAX_CONCURRENCY)) as pool:
            futures = [pool.submit(_job, v, c, i) for v, c, i in jobs]
            for done, fut in enumerate(as_completed(futures), start=1):
                run = fut.result()
                scored_runs.append(run)
                _emit(event_callback, {"type": "run", "completed": done, "total": len(jobs), "run": _run_summary(run)})

        matrix = build_matrix(
            variants=variants,
            cases=[c.to_dict() for c in cases],
            runs=scored_runs,
            metrics=selected_metrics,
            gates=gates,
            static_gates=static_gates,
            original_instructions=original,
        )
        matrix["not_applicable"] = not_applicable
        _emit(event_callback, {"type": "matrix", "matrix": matrix})

        version_unchanged = live_version == record.get("base_version")
        decision = decide(matrix, AGENT_EVAL_AUTO_APPLY_MARGIN, AGENT_EVAL_MAX_METRIC_DROP, version_unchanged)
        _emit(event_callback, {"type": "decision", "decision": decision})

        evaluation = {
            "mode": mode,
            "metric_groups": groups,
            "judge_mode": AGENT_EVAL_JUDGE_MODE,
            "inciting_judge": (inciting_judge or {}).get("name"),
            "variants": variants,
            "cases": [c.to_dict() for c in cases],
            "runs": scored_runs,
            "matrix": matrix,
            "decision": decision,
            "dspy": dspy_info,
            "live_version_at_eval": live_version,
            "started_at": datetime.fromtimestamp(started, timezone.utc).isoformat(),
            "finished_at": _now(),
            "duration_ms": int((time.time() - started) * 1000),
        }

        recommendation: Optional[Dict[str, Any]] = None
        if decision["decision"] != "KEEP_ORIGINAL":
            winner_id = decision.get("winner")
            winner_variant = next((v for v in variants if v["id"] == winner_id), None)
            if winner_variant:
                recommendation = {
                    "variant_id": winner_id,
                    "label": winner_variant.get("label") or winner_id,
                    "strategy": winner_variant.get("strategy"),
                    "instructions": winner_variant.get("instructions") or "",
                    "diff": winner_variant.get("diff") or "",
                    "rationale": winner_variant.get("rationale") or "",
                    "decision": decision["decision"],
                    "recommended_at": _now(),
                }

        record = store.update_record(
            record_id,
            {"status": "evaluated", "evaluation": evaluation, "recommendation": recommendation},
        ) or record
        fix_history.record_agent_evaluation(record.get("history_entry_id"), evaluation)

        if recommendation is not None:
            _emit(event_callback, {"type": "recommended", "recommendation": recommendation})

        _emit(event_callback, {"type": "done", "record": record})
        return record
    except Exception as exc:
        store.update_record(record_id, {"status": "failed"})
        fix_history.record_agent_error(record.get("history_entry_id"), str(exc))
        raise


# ── Retired API apply & rollback (recommendation-only Route A) ──────────────

def apply(record_id: str, variant_id: str, auto: bool = False) -> Dict[str, Any]:
    """
    Deprecated: Route A is recommendation-only and no longer updates live agent
    instructions over API. Inspect `record["recommendation"]` instead.
    """
    del variant_id, auto
    _load(record_id)
    raise RecommendationOnlyError(
        "Route A is recommendation-only: live agent instruction updates via API are disabled. "
        "Review and apply the recommended instruction manually in your agent code or configuration."
    )


def rollback(record_id: str) -> Dict[str, Any]:
    """Deprecated: Route A does not mutate live agents over API, so rollback is disabled."""
    _load(record_id)
    raise RecommendationOnlyError(
        "Route A is recommendation-only: live agent rollbacks via API are disabled."
    )
