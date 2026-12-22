"""
app/services/autofix/agent_instruction_eval/dspy_optimizer.py
--------------------------------------------------------------
DSPy mode: searches for better agent instructions with GEPA, the reflective prompt optimizer
behind dspy.GEPA (the `gepa` package DSPy builds on).

GEPA is driven through a custom adapter rather than a dspy.Module, so every evaluation runs
the REAL agent (runner.run_variant_once with the candidate instructions) instead of a DSPy
prompt imitating it. Each run is scored with the matrix's own metric scorer, and the judges'
written analysis is returned as feedback for GEPA's reflection step. So GEPA optimizes for
exactly what the matrix measures; its best instructions then go through the full matrix as
variant D.

The teacher (reflection LM) is steered with our own reflection prompt: it is told the diagnosed
root cause, the agent's real tools, and to keep the original business rules. The failing input
and the synthetic defect probes are in the training set and carry a "defect resolved?" verdict
in their feedback, so the teacher sees whether each rewrite fixes the actual defect.

Needs the optional dependency group:  uv sync --extra agent-opt
"""

from __future__ import annotations

import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from app.core.config import (
    AGENT_DSPY_MAX_METRIC_CALLS,
    AGENT_EVAL_CANDIDATE_MODEL,
    AGENT_EVAL_JUDGE_MODEL,
    AGENT_EVAL_MAX_CONCURRENCY,
)
from app.integrations.mistral.client import get_mistral_client
from app.services.autofix.agent_instruction_eval import metrics as M
from app.services.autofix.agent_instruction_eval.candidates import describe_tools
from app.services.autofix.agent_instruction_eval.runner import run_variant_once
from app.services.autofix.agent_instruction_eval.test_cases import TestCase

log = logging.getLogger("mistral_obs.services.agent_eval.dspy")

COMPONENT = "instructions"

# GEPA replaces {curr} with the current instructions and {side} with the examples (input, agent
# output, score and grader feedback). The rest steers the teacher towards the fix.
_REFLECTION_TEMPLATE = """I am improving the system instructions of a production AI agent. The current instructions are:
```
{curr}
```

WHAT MUST BE FIXED. A real run failed with this diagnosed root cause:
{root_cause}

TOOLS THE AGENT HAS (the only tools it can call):
{tools}

Below are inputs the agent received with the current instructions, what it answered (and which
tools it called), its score from 0 to 1, and a grader's feedback. Lines starting with
"Original defect NOT resolved" mean the run still shows the root cause above.
{side}

Write new instructions for the agent:
1. Fix the root cause with explicit, imperative rules. This matters most.
2. Use the feedback to fix any other weakness that repeats across the examples.
3. Keep every business rule, constraint, persona detail and output format of the current
   instructions, unless the root cause says that rule causes the defect.
4. Refer only to the tools listed above, by their exact names. Never invent tools or tool arguments.
5. Write general rules, not answers to these particular examples; the agent will see new inputs.
6. Keep the result no more than about 1.5x the length of the current instructions.

Provide the new instructions within ``` blocks."""


def _gepa_placeholders() -> tuple[str, str]:
    """The template placeholders of the installed gepa (renamed after 0.0.x)."""
    from gepa.strategies.instruction_proposal import InstructionProposalSignature
    if "<curr_param>" in InstructionProposalSignature.default_prompt_template:
        return "<curr_param>", "<side_info>"
    return "<curr_instructions>", "<inputs_outputs_feedback>"


def build_reflection_template(root_cause: str, agent_config: Dict[str, Any]) -> str:
    """The teacher prompt for this agent: GEPA placeholders plus root cause, tools and rules."""
    curr, side = _gepa_placeholders()
    return _REFLECTION_TEMPLATE.format(
        curr=curr,
        side=side,
        root_cause=root_cause.strip()[:2000] or "(no diagnosis available; improve on the feedback)",
        tools=describe_tools(agent_config),
    )


def _require_gepa() -> Any:
    try:
        import gepa  # noqa: F401  (installed with dspy)
        from gepa.core.adapter import EvaluationBatch
        return EvaluationBatch
    except ImportError as exc:
        raise RuntimeError(
            "DSPy mode needs the optional 'agent-opt' dependencies. Install them with: uv sync --extra agent-opt"
        ) from exc


def _reflection_lm(prompt: str | List[Dict[str, Any]]) -> str:
    """GEPA's teacher LM: proposes improved instructions from the reflective dataset."""
    messages = prompt if isinstance(prompt, list) else [{"role": "user", "content": prompt}]
    res = get_mistral_client().chat.complete(
        model=AGENT_EVAL_CANDIDATE_MODEL,
        messages=messages,
        temperature=0.7,
    )
    return (res.choices[0].message.content or "") if res and getattr(res, "choices", None) else ""


class AgentInstructionAdapter:
    """GEPA adapter: candidate = {"instructions": text}; one data instance = one TestCase."""

    # No custom proposer: GEPA's reflective proposer uses reflection_lm
    propose_new_texts = None

    def __init__(
        self,
        agent_config: Dict[str, Any],
        metrics: Sequence[M.Metric],
        root_cause: str,
        on_progress: Callable[[int, float], None],
    ) -> None:
        self.agent_config = agent_config
        self.original = str(agent_config.get("instructions") or "")
        self.metrics = [m for m in metrics if m.source == "llm"]
        self.root_cause = root_cause
        self.on_progress = on_progress
        self.calls = 0
        self.best = 0.0
        self._lock = threading.Lock()
        self._EvaluationBatch = _require_gepa()

    def _score_case(self, case: TestCase, instructions: str) -> Dict[str, Any]:
        run = run_variant_once(
            self.agent_config, instructions, case.message,
            variant_id="dspy", case_id=case.case_id, run_index=0,
            recorded_tool_outputs=case.recorded_tool_outputs,
        ).to_dict()
        if run.get("error"):
            return {"run": run, "score": 0.0, "feedback": f"The run failed: {run['error']}"}

        transcript = M.format_transcript(case.message, run, self.original, self.agent_config)
        scored = M.score_run_combined(transcript, self.metrics, False, AGENT_EVAL_JUDGE_MODEL, root_cause=self.root_cause)
        pairs = [(m.weight, scored[m.key]["score"]) for m in self.metrics
                 if scored.get(m.key, {}).get("score") is not None]
        total_w = sum(w for w, _ in pairs)
        score = sum(w * s for w, s in pairs) / total_w if total_w else 0.0
        feedback = [f"{m.label}: {scored[m.key]['analysis']}" for m in self.metrics if scored.get(m.key, {}).get("analysis")]

        if case.probes_defect and self.root_cause:
            resolved, analysis = M.check_defect_resolved(transcript, None, self.root_cause, AGENT_EVAL_JUDGE_MODEL)
            if resolved is False:
                score *= 0.25  # runs that show the diagnosed defect must stop failing
            feedback.insert(0, f"Original defect {'resolved' if resolved else 'NOT resolved'}: {analysis}")
        return {"run": run, "score": round(score, 4), "feedback": "\n".join(feedback)}

    def evaluate(self, batch: List[TestCase], candidate: Dict[str, str], capture_traces: bool = False) -> Any:
        instructions = candidate[COMPONENT]
        with ThreadPoolExecutor(max_workers=max(1, AGENT_EVAL_MAX_CONCURRENCY)) as pool:
            results = list(pool.map(lambda c: self._score_case(c, instructions), batch))

        scores = [r["score"] for r in results]
        with self._lock:
            self.calls += len(batch)
            if scores:
                self.best = max(self.best, sum(scores) / len(scores))
            self.on_progress(self.calls, self.best)

        trajectories = None
        if capture_traces:
            trajectories = [
                {"input": c.message, "run": r["run"], "feedback": r["feedback"], "score": r["score"]}
                for c, r in zip(batch, results, strict=True)
            ]
        return self._EvaluationBatch(
            outputs=[r["run"].get("text") or "" for r in results],
            scores=scores,
            trajectories=trajectories,
        )

    def make_reflective_dataset(
        self, candidate: Dict[str, str], eval_batch: Any, components_to_update: List[str]
    ) -> Mapping[str, Sequence[Mapping[str, Any]]]:
        records = []
        for t in eval_batch.trajectories or []:
            calls = [{"tool": c.get("name"), "arguments": c.get("arguments")} for c in t["run"].get("tool_calls") or []]
            records.append({
                "Inputs": t["input"],
                "Generated Outputs": (t["run"].get("text") or "(no text)")
                + (f"\nTool calls: {json.dumps(calls, default=str)}" if calls else ""),
                "Feedback": f"Score {t['score']:.2f}. {t['feedback']}",
            })
        return {comp: records for comp in components_to_update}


def _split(cases: List[TestCase]) -> tuple[List[TestCase], List[TestCase]]:
    """
    Train on the failing case + synthetic + half of the historical cases; select on the failing
    case + the other half. The failing case is in both: the teacher only sees training feedback,
    and the real failure is the most useful thing for it to see.
    """
    failing = [c for c in cases if c.source == "failing"]
    historical = [c for c in cases if c.source == "historical"]
    synthetic = [c for c in cases if c.source == "synthetic"]
    train = failing + synthetic + historical[::2]
    val = failing + historical[1::2]
    if not train:
        train = list(cases)
    if not val:
        val = list(cases)
    return train, val


def optimize_instructions(
    agent_config: Dict[str, Any],
    seed_variants: List[Dict[str, Any]],
    cases: List[TestCase],
    metrics: Sequence[M.Metric],
    root_cause: str,
    event_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    max_metric_calls: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Runs GEPA from the original instructions. Returns
    {"instructions", "rationale", "metric_calls", "best_val_score", "candidates_explored"}.
    """
    _require_gepa()
    import gepa

    def _progress(calls: int, best: float) -> None:
        if event_callback:
            try:
                event_callback({"type": "dspy_progress", "metric_calls": calls, "best_score": round(best, 4)})
            except Exception:
                pass

    seed = next((v["instructions"] for v in seed_variants if v["id"] == "original"), "") or str(
        agent_config.get("instructions") or ""
    )
    train, val = _split(cases)
    adapter = AgentInstructionAdapter(agent_config, metrics, root_cause, _progress)

    result = gepa.optimize(
        seed_candidate={COMPONENT: seed},
        trainset=train,
        valset=val,
        adapter=adapter,
        reflection_lm=_reflection_lm,
        reflection_prompt_template=build_reflection_template(root_cause, agent_config),
        max_metric_calls=max_metric_calls or AGENT_DSPY_MAX_METRIC_CALLS,
        reflection_minibatch_size=min(3, len(train)),
        seed=0,
        raise_on_exception=False,
    )
    best = result.best_candidate
    best_text = best.get(COMPONENT, "") if isinstance(best, dict) else str(best)
    scores = list(result.val_aggregate_scores or [])
    best_score = max(scores) if scores else None
    return {
        "instructions": best_text if best_text.strip() != seed.strip() else "",
        "rationale": (
            f"GEPA explored {len(result.candidates)} instruction set(s) in {adapter.calls} agent runs; "
            f"best validation score {best_score:.2f}." if best_score is not None else "GEPA produced no scored candidate."
        ),
        "metric_calls": adapter.calls,
        "best_val_score": best_score,
        "candidates_explored": len(result.candidates),
        "train_cases": [c.case_id for c in train],
        "val_cases": [c.case_id for c in val],
    }
