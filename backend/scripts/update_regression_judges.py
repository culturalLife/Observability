"""
update_regression_judges.py
----------------------------
Updates the two regression judges (Instruction Adherence & Answer Completeness)
to use a 1-5 scale (1=worst, 5=best match) instead of the broken [1.0-1.0] range.
"""
import os, sys, json
from dotenv import load_dotenv

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8")

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))  # backend/
sys.path.insert(0, backend_dir)
load_dotenv(os.path.join(backend_dir, ".env"))

from app.services.evaluation.judge_service import get_judges_list, update_judge_config

# Regression judges to fix — matched by name
REGRESSION_UPDATES = {
    "Instruction Adherence & Format Conformance": {
        "output_config": {
            "type": "REGRESSION",
            "min": 1.0,
            "max": 5.0,
            "min_description": "Complete failure to follow instructions or major constraint violation.",
            "max_description": "100% perfect adherence to all system instructions, formatting rules, and constraints.",
        },
        "instructions": """You are an expert LLM Judge evaluating instruction adherence.
Compare the ASSISTANT_OUTPUT against the SYSTEM_PROMPT instructions and USER_REQUEST.

Evaluate the following criteria:
1. Did the assistant follow all explicit constraints (format, word limit, tone, language)?
2. Did the assistant satisfy negative constraints ("Do not use X", "Never include Y")?
3. If JSON or structured output was requested, is the schema valid and strictly followed?

Scoring Rubric (1 to 5):
- 5: Perfect adherence. All constraints, formatting rules, and instructions satisfied.
- 4: Minor non-critical formatting flaw, but all main instructions and constraints followed.
- 3: Partial adherence. Followed overall intent but violated one explicit constraint.
- 2: Major violations. Ignored formatting requirements or negative constraints.
- 1: Complete failure to follow system instructions.""",
    },
    "Answer Completeness & Response Quality": {
        "output_config": {
            "type": "REGRESSION",
            "min": 1.0,
            "max": 5.0,
            "min_description": "Completely incomplete, evasive, hallucinated, or irrelevant response.",
            "max_description": "Comprehensive, highly accurate, directly addresses all parts of the user request.",
        },
        "instructions": """You are an expert LLM Judge evaluating answer completeness and response quality.
Analyze the USER_REQUEST and the corresponding ASSISTANT_OUTPUT.

Evaluate the following criteria:
1. Does the response answer ALL sub-questions or requirements stated in the request?
2. Is the response logical, self-consistent, and clear?
3. Does the assistant avoid evasive or partially complete statements?

Scoring Rubric (1 to 5):
- 5: Comprehensive and complete. Every aspect of the user request is thoroughly answered.
- 4: Mostly complete, missing only minor non-essential details.
- 3: Partially answered. Missed at least one significant sub-question.
- 2: Inadequate response. Answered superficially or ignored core user intent.
- 1: Completely irrelevant, refusal without justification, or empty response.""",
    },
}

print("=" * 60)
print("  Updating Regression Judges to 1-5 Scale")
print("=" * 60)

all_judges = get_judges_list().get("judges", [])
print(f"\nFetched {len(all_judges)} registered judges.")

results = []
for judge in all_judges:
    j_name = judge.get("name", "")
    j_id = judge.get("id")
    output = judge.get("output", {})
    j_type = output.get("type", "")

    if j_name in REGRESSION_UPDATES and j_type == "REGRESSION":
        update = REGRESSION_UPDATES[j_name]
        print(f"\n  Updating: '{j_name}' (id={j_id})")
        print(f"    Current range: [{output.get('min')} - {output.get('max')}]")
        print("    New range:     [1.0 - 5.0]")
        try:
            res = update_judge_config(
                judge_id=j_id,
                output_config=update["output_config"],
                instructions=update["instructions"],
            )
            updated = res.get("judge", {})
            new_output = updated.get("output", {})
            print(f"    [SUCCESS] New range: [{new_output.get('min')} - {new_output.get('max')}]")
            results.append({"name": j_name, "id": j_id, "status": "updated"})
        except Exception as e:
            print(f"    [ERROR] {e}")
            results.append({"name": j_name, "id": j_id, "status": "error", "error": str(e)})
    else:
        print(f"  Skipping: '{j_name}' (type={j_type}) — no update needed")

print("\n" + "=" * 60)
print("SUMMARY:")
print(json.dumps(results, indent=2))
print("=" * 60)
