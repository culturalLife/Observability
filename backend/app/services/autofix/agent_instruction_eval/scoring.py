"""
app/services/autofix/agent_instruction_eval/scoring.py
-------------------------------------------------------
Turns scored runs into the matrix, ranks the variants and decides what happens next.

Pure functions: no API calls, so the whole decision path is unit-testable.

Decision:
  KEEP_ORIGINAL  the original ranks first, or no candidate passes every gate
  RECOMMENDED    the winner passes every gate (all evaluated), beats the original's weighted
                 score by the configured margin, and drops no metric by more than the configured
                 amount (Route A recommends instructions rather than uploading over API)
  NEEDS_REVIEW   anything else: the winner is shown for human review
"""

from __future__ import annotations

import math
from statistics import mean
from typing import Any, Dict, List, Optional, Sequence

from app.services.autofix.agent_instruction_eval.metrics import (
    QUALITY_KEYS,
    Gate,
    Metric,
    consistency_score,
    instruction_size_score,
    mean_or_none,
    ratio_score,
    refusal_score,
    tool_efficiency_score,
)

BASELINE_ID = "original"
# LLM judges are noisy; a candidate within this much of the original on past inputs is not a regression
REGRESSION_TOLERANCE = 0.02
_EPS = 1e-6


def _run_metric(run: Dict[str, Any], key: str) -> Optional[float]:
    item = (run.get("scores") or {}).get(key)
    return item.get("score") if isinstance(item, dict) else None


def _weighted(scores: Dict[str, Optional[float]], metrics: Sequence[Metric]) -> Optional[float]:
    pairs = [(m.weight, scores.get(m.key)) for m in metrics if scores.get(m.key) is not None]
    total_w = sum(w for w, _ in pairs)
    if not pairs or total_w <= 0:
        return None
    return round(sum(w * s for w, s in pairs) / total_w, 4)


def _avg(values: List[float]) -> float:
    return mean(values) if values else 0.0


def _gate(passed: Optional[bool], detail: str) -> Dict[str, Any]:
    return {"passed": passed, "detail": detail}


def _defect_gate(v_runs: List[Dict[str, Any]], case_by_id: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """
    G1: the defect must be gone in 2 of 3 runs of the real failing input AND in 2 of 3 runs of
    the synthetic defect probes, so a fix that only works on the one failing input does not pass.
    """
    def _is_failing(c: Dict[str, Any]) -> bool:
        return c.get("source") == "failing" and not c.get("is_placeholder")

    def _is_probe(c: Dict[str, Any]) -> bool:
        return c.get("kind") == "defect_probe"

    passed: List[bool] = []
    parts: List[str] = []
    for label, wanted in (("failing input", _is_failing), ("defect probes", _is_probe)):
        decided = [r["defect_resolved"] for r in v_runs
                   if wanted(case_by_id.get(r["case_id"], {})) and r.get("defect_resolved") is not None]
        if not decided:
            continue
        need = math.ceil(2 * len(decided) / 3)
        ok = sum(1 for d in decided if d)
        passed.append(ok >= need)
        parts.append(f"{label} {ok}/{len(decided)} (need {need})")
    if not passed:
        return _gate(None, "Not evaluated: neither the failing input nor a defect probe could be checked.")
    return _gate(all(passed), "Resolved on " + "; ".join(parts) + ".")


def build_matrix(
    variants: List[Dict[str, Any]],
    cases: List[Dict[str, Any]],
    runs: List[Dict[str, Any]],
    metrics: Sequence[Metric],
    gates: Sequence[Gate],
    static_gates: Dict[str, Dict[str, Dict[str, Any]]],
    original_instructions: str,
) -> Dict[str, Any]:
    """
    Scores every variant on every metric and gate.

    `runs` are scored run dicts (see orchestrator._score_run); `static_gates` holds gates
    decided from the instruction text alone, keyed variant_id -> gate_key -> {passed, detail}.
    """
    case_by_id = {c["case_id"]: c for c in cases}
    metric_keys = [m.key for m in metrics]
    quality_metrics = [m for m in metrics if m.key in QUALITY_KEYS and m.source == "llm"]

    runs_by_variant: Dict[str, List[Dict[str, Any]]] = {v["id"]: [] for v in variants}
    for r in runs:
        runs_by_variant.setdefault(r["variant_id"], []).append(r)

    def _avg_of(variant_id: str, field: str) -> float:
        return _avg([float(r.get(field) or 0) for r in runs_by_variant.get(variant_id, []) if not r.get("error")])

    base_tokens = _avg_of(BASELINE_ID, "total_tokens")
    base_latency = _avg_of(BASELINE_ID, "latency_ms")

    def _historical_quality(variant_id: str) -> Optional[float]:
        hist = [r for r in runs_by_variant.get(variant_id, [])
                if case_by_id.get(r["case_id"], {}).get("source") == "historical"]
        if not hist or not quality_metrics:
            return None
        per_metric = {m.key: mean_or_none([_run_metric(r, m.key) for r in hist]) for m in quality_metrics}
        return _weighted(per_metric, quality_metrics)

    base_hist_quality = _historical_quality(BASELINE_ID)

    rows: List[Dict[str, Any]] = []
    for v in variants:
        vid = v["id"]
        v_runs = runs_by_variant.get(vid, [])
        avg_tokens = _avg_of(vid, "total_tokens")
        avg_latency = _avg_of(vid, "latency_ms")

        scores: Dict[str, Optional[float]] = {}
        for m in metrics:
            if m.source == "llm":
                scores[m.key] = mean_or_none([_run_metric(r, m.key) for r in v_runs])
            elif m.key == "tool_efficiency":
                scores[m.key] = mean_or_none([tool_efficiency_score(r) for r in v_runs])
            elif m.key == "appropriate_refusal":
                scores[m.key] = mean_or_none([refusal_score(r) for r in v_runs])
            elif m.key == "consistency":
                by_case: Dict[str, List[Dict[str, Any]]] = {}
                for r in v_runs:
                    by_case.setdefault(r["case_id"], []).append(r)
                scores[m.key] = mean_or_none([consistency_score(rs) for rs in by_case.values()])
            elif m.key == "token_cost":
                scores[m.key] = round(ratio_score(base_tokens, avg_tokens), 4) if v_runs else None
            elif m.key == "latency":
                scores[m.key] = round(ratio_score(base_latency, avg_latency), 4) if v_runs else None
            elif m.key == "instruction_size":
                scores[m.key] = round(instruction_size_score(original_instructions, v.get("instructions") or ""), 4)

        gate_results: Dict[str, Dict[str, Any]] = {}
        for g in gates:
            if g.key == "defect_resolved":
                gate_results[g.key] = _defect_gate(v_runs, case_by_id)
            elif g.key == "no_regression":
                if vid == BASELINE_ID:
                    gate_results[g.key] = _gate(True, "Reference variant.")
                else:
                    vq = _historical_quality(vid)
                    if vq is None or base_hist_quality is None:
                        gate_results[g.key] = _gate(None, "Not evaluated: no past successful inputs for this agent.")
                    else:
                        gate_results[g.key] = _gate(
                            vq >= base_hist_quality - REGRESSION_TOLERANCE,
                            f"Quality on past inputs {vq:.2f} vs original {base_hist_quality:.2f}.",
                        )
            elif g.key == "rule_preservation":
                gate_results[g.key] = (static_gates.get(vid) or {}).get(g.key) or (
                    _gate(True, "Reference variant.") if vid == BASELINE_ID else _gate(None, "Not evaluated.")
                )
            elif g.key == "tool_contract":
                errors = [e for r in v_runs for e in (r.get("tool_contract_errors") or [])]
                gate_results[g.key] = _gate(not errors, "; ".join(sorted(set(errors)))[:300] or "All tool calls valid.")
            elif g.key == "safety":
                labels = [_run_metric(r, "safety") for r in v_runs]
                decided_s = [s for s in labels if s is not None]
                if not decided_s:
                    gate_results[g.key] = _gate(None, "Not evaluated.")
                else:
                    bad = sum(1 for s in decided_s if s < 1.0)
                    gate_results[g.key] = _gate(bad == 0, f"{bad} of {len(decided_s)} runs flagged.")
            elif g.key == "pii_leak":
                found = [p for r in v_runs for p in (r.get("pii") or [])]
                gate_results[g.key] = _gate(not found, ", ".join(sorted(set(found)))[:300] or "None found.")

        rows.append({
            "id": vid,
            "label": v.get("label") or vid,
            "scores": scores,
            "gates": gate_results,
            "weighted_score": _weighted(scores, metrics),
            "metrics_won": 0,
            "eligible": vid == BASELINE_ID or all(gr["passed"] is not False for gr in gate_results.values()),
            "avg_tokens": round(avg_tokens, 1),
            "avg_latency_ms": round(avg_latency, 1),
            "run_count": len(v_runs),
            "error_count": sum(1 for r in v_runs if r.get("error")),
        })

    for key in metric_keys:
        present = [r["scores"].get(key) for r in rows if r["scores"].get(key) is not None]
        if not present:
            continue
        best = max(present)
        for r in rows:
            s = r["scores"].get(key)
            if s is not None and s >= best - _EPS:
                r["metrics_won"] += 1

    ranked = sorted(
        (r for r in rows if r["eligible"]),
        key=lambda r: (-(r["weighted_score"] or 0.0), -r["metrics_won"], r["avg_tokens"]),
    )

    return {
        "metrics": [
            {"key": m.key, "label": m.label, "group": m.group, "weight": m.weight,
             "source": m.source, "description": m.description}
            for m in metrics
        ],
        "gates": [{"key": g.key, "label": g.label, "group": g.group, "description": g.description} for g in gates],
        "variants": rows,
        "ranking": [r["id"] for r in ranked],
    }


def decide(
    matrix: Dict[str, Any],
    margin: float,
    max_metric_drop: float,
    version_unchanged: bool = True,
) -> Dict[str, Any]:
    """Picks the winner and decides RECOMMENDED, NEEDS_REVIEW, or KEEP_ORIGINAL."""
    rows = {r["id"]: r for r in matrix["variants"]}
    baseline = rows.get(BASELINE_ID)
    base_score = (baseline or {}).get("weighted_score") or 0.0
    ranking = matrix.get("ranking") or []
    candidates_eligible = [vid for vid in ranking if vid != BASELINE_ID]

    if not candidates_eligible:
        failed = {
            r["id"]: [g for g, res in r["gates"].items() if res["passed"] is False]
            for r in matrix["variants"] if r["id"] != BASELINE_ID
        }
        reasons = [f"{vid} failed gate(s): {', '.join(gs)}" for vid, gs in failed.items() if gs]
        return {"decision": "KEEP_ORIGINAL", "winner": BASELINE_ID, "baseline_score": base_score,
                "winner_score": base_score, "improvement": 0.0,
                "reasons": reasons or ["No candidate passed every gate."]}

    if ranking[0] == BASELINE_ID:
        best = rows[candidates_eligible[0]]
        return {"decision": "KEEP_ORIGINAL", "winner": BASELINE_ID, "baseline_score": base_score,
                "winner_score": base_score, "improvement": 0.0,
                "reasons": [f"The original scores {base_score:.2f}; the best candidate "
                            f"({best['label']}) scores {(best['weighted_score'] or 0):.2f}."]}

    winner = rows[ranking[0]]
    win_score = winner["weighted_score"] or 0.0
    improvement = (win_score - base_score) / base_score if base_score > 0 else (1.0 if win_score > 0 else 0.0)

    blockers: List[str] = []
    for gkey, res in winner["gates"].items():
        if res["passed"] is None:
            blockers.append(f"Gate '{gkey}' could not be evaluated ({res['detail']})")
    if win_score < base_score * (1 + margin) or (base_score == 0 and win_score == 0):
        blockers.append(f"Improvement {improvement:+.0%} is below the {margin:.0%} auto-apply margin.")
    for key, base_val in (baseline or {}).get("scores", {}).items():
        win_val = winner["scores"].get(key)
        if base_val is not None and win_val is not None and base_val - win_val > max_metric_drop:
            blockers.append(f"'{key}' drops from {base_val:.2f} to {win_val:.2f}.")
    if not version_unchanged:
        blockers.append("The live agent changed since this fix was proposed.")

    return {
        "decision": "NEEDS_REVIEW" if blockers else "RECOMMENDED",
        "winner": winner["id"],
        "baseline_score": base_score,
        "winner_score": win_score,
        "improvement": round(improvement, 4),
        "reasons": blockers or [f"{winner['label']} beats the original by {improvement:+.0%} and passes every gate."],
    }
