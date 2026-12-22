"""
update_all_judges.py
--------------------
Updates Goal Attainment and Tool-Call judge instructions in Mistral Cloud
to correctly handle batch OTel trace evaluation context.
"""
import os, sys, json
from dotenv import load_dotenv

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8")

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))  # backend/
sys.path.insert(0, backend_dir)
load_dotenv(os.path.join(backend_dir, ".env"))

from app.services.evaluation.judge_service import get_judges_list, update_judge_config

JUDGE_UPDATES = {
    "Workflow Goal Attainment": {
        "instructions": """You are an expert Evaluator analyzing multi-agent workflow execution traces.
You will receive WORKFLOW_OBJECTIVE, AGENT_HANDOFF_STEPS, and FINAL_RESULT sections.

CRITICAL RULES for classification:
1. If all entries in AGENT_HANDOFF_STEPS have status "ok" and no FAILURE_DETAILS are present -> GOAL_ACHIEVED.
2. Operational outcomes like "needs_review: true", "auto_approved: false", or validation warnings in FINAL_RESULT are VALID SUCCESSFUL OUTPUTS. They mean the workflow correctly detected issues and routed the document for human review. They are NOT failures.
3. Only output GOAL_FAILED if: a step has status "error", an unhandled exception appears in FAILURE_DETAILS, or no FINAL_RESULT was produced.
4. Only output LOOP_THRASH_DETECTED if the same activity appears 3+ times in AGENT_HANDOFF_STEPS.
5. PARTIAL_SUCCESS: The main objective was partially completed but one or more non-critical steps failed.

Classification Labels:
- GOAL_ACHIEVED: All activity steps completed without errors. Final output was produced (even if needs_review=true).
- PARTIAL_SUCCESS: Main objective partially completed; one or more non-critical steps had errors.
- GOAL_FAILED: An activity crashed, threw an unhandled exception, or no final output was produced.
- LOOP_THRASH_DETECTED: Agents repeatedly retried the same failing activity 3+ times.""",
    },
    "Tool-Call & Parameter Validity": {
        "instructions": """You are an expert Evaluator inspecting tool-call telemetry from multi-agent workflow traces.
You will receive USER_INTENT, AVAILABLE_TOOLS, and TOOL_CALLS_EXECUTED sections.

TOOL_CALLS_EXECUTED contains a batch of tool calls made during the workflow. Each entry includes:
- tool_name: the tool that was called (this is the CHOSEN_TOOL)
- arguments: the input parameters passed (these are the TOOL_ARGUMENTS)
- result: the output returned
- status: "ok" if it completed without error

Evaluate the ENTIRE batch collectively:
- If all tool calls have structurally valid arguments grounded in the workflow context -> CORRECT_CALL
- If any tool has clearly malformed, wrong-type, or hallucinated arguments -> INVALID_ARGUMENTS
- If a tool was called when no tool was needed -> UNNECESSARY_CALL
- If a clearly wrong tool was selected for the task -> WRONG_TOOL_SELECTED

IMPORTANT: An empty result like {"fields": []} or {"has_signature": false} is a VALID tool result, not an argument error.
Only flag INVALID_ARGUMENTS if the INPUT arguments (not the output) are malformed.

Classification Labels:
- CORRECT_CALL: All tools selected are appropriate and all input arguments are valid and grounded.
- INVALID_ARGUMENTS: A tool's INPUT arguments are malformed, wrong type, missing required fields, or hallucinated.
- WRONG_TOOL_SELECTED: A clearly inappropriate tool was selected for the given intent.
- UNNECESSARY_CALL: A tool was invoked when no tool call was needed.""",
    },
}

print("=" * 60)
print("  Updating Goal & Tool Judge Instructions")
print("=" * 60)

all_judges = get_judges_list().get("judges", [])
print(f"\nFetched {len(all_judges)} judges.")

results = []
for judge in all_judges:
    j_name = judge.get("name", "")
    j_id = judge.get("id")

    if j_name in JUDGE_UPDATES:
        update = JUDGE_UPDATES[j_name]
        print(f"\n  Updating: '{j_name}' (id={j_id})")
        try:
            res = update_judge_config(
                judge_id=j_id,
                instructions=update["instructions"],
            )
            print("    [SUCCESS]")
            results.append({"name": j_name, "id": j_id, "status": "updated"})
        except Exception as e:
            print(f"    [ERROR] {e}")
            results.append({"name": j_name, "id": j_id, "status": "error", "error": str(e)})
    else:
        print(f"  Skipping: '{j_name}'")

print("\n" + "=" * 60)
print("SUMMARY:")
print(json.dumps(results, indent=2))
print("=" * 60)
