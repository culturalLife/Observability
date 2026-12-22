# Mistral Vibe CLI — Complete Verification Context & Prompt Specification

This document captures the exact, unedited prompt and contextual payload passed into the **Mistral Vibe CLI** subprocess (`vibe -p "<PROMPT>" --workdir <REPO> --trust --auto-approve`) during the Autonomous Verification phase.

---

## 1. System Invocation Overview

When the user clicks **"Run Mistral Vibe Verification"** (or **"Re-run Verification"**), the backend verification engine (`vibe_verification_service.py`) executes:

```powershell
vibe -p "<TASK_PROMPT>" \
     --workdir "C:\Users\Himanshu\Downloads\Document-Ai-branch-vm2\backend-v2\trial-workflow" \
     --trust \
     --auto-approve \
     --disabled-tools grep \
     --output text
```

### Environment Variables Injected:
* `MISTRAL_API_KEY`: `<CLEAN_API_KEY>`
* `VIBE_MISTRAL_API_KEY`: `<CLEAN_API_KEY>`
* `VIBE_MODEL`: `codestral-latest` (defaults to `mistral-medium-3.5` if active)
* `PYTHONUNBUFFERED`: `1`

---

## 2. Complete Context & Prompt Passed to Mistral Vibe

Below is the **exact prompt string** passed via the `-p` flag to Mistral Vibe:

```markdown
You are Mistral Vibe, an autonomous software engineering agent.
You have full tool execution permissions enabled (file tools, shell tool). Use your tools directly to complete the task.

CRITICAL EXECUTION CONSTRAINTS:
1. STRICT TARGET SCOPE: Focus EXCLUSIVELY on file 'src/examples/ecommerce_claims/activities.py'. DO NOT browse, read, or explore unrelated repository files (e.g. telemetry.py, workflow.py, or other directories).
2. RECOMMENDATION-DRIVEN FIX: There are NO hardcoded before/after diffs. Read the root cause diagnosis and recommendation below, then modify `src/examples/ecommerce_claims/activities.py` directly.
3. MINIMAL TURNS: Perform the fix, write the test harness, run it, and return the verdict immediately.

TASK GOAL:
Diagnose, fix, and verify component 'VerificationToolAgent' in file 'src/examples/ecommerce_claims/activities.py'.

ROOT CAUSE DIAGNOSIS:
The 'check_warehouse_inventory' tool call failed because the arguments were improperly constructed. Specifically, the 'warehouse_id' parameter was missing or incorrectly mapped from the order details, leading to an invalid tool call.

REMEDIATION RECOMMENDATION (TOOL_SCHEMA_OR_PARAMETER_FIX):
Update the 'check_warehouse_inventory' tool call in the 'verify_order_and_inventory_tools' activity to ensure all required parameters, including 'warehouse_id', are correctly mapped and passed. Specifically, modify the tool execution logic to extract 'warehouse_id' from the order details or set a default value if unavailable, and pass it in the 'arguments' dictionary for the tool result.

EXECUTION & VERIFICATION INSTRUCTIONS:

STEP 1 — INSPECT AND FIX CODE IN `src/examples/ecommerce_claims/activities.py`:
- Use your read_file tool to open `src/examples/ecommerce_claims/activities.py` directly.
- Apply the code modification directly to `src/examples/ecommerce_claims/activities.py` using edit_file to implement the recommendation above.
- If the required fix is already present in `src/examples/ecommerce_claims/activities.py`, proceed immediately to Step 2.

STEP 2 — WRITE THE DYNAMIC TEST HARNESS:
- Use your write_file tool to create `_vibe_test_harness.py` with the following EXACT content:

import sys
import json
import traceback
import importlib
import inspect
import typing
import asyncio

# Ensure src/ is on the Python module search path
sys.path.insert(0, "src")

test_inputs = json.loads(r"""[
  {
    "input_set_id": 1,
    "description": "Trace failure scenario",
    "inputs": {
      "claim": {
        "claim_id": "CLM-55221",
        "order_id": "ORD-55221",
        "customer_id": "CUST-4414",
        "claim_type": "damaged_goods",
        "product_description": "Wireless Noise-Canceling Headphones",
        "incident_details": "Right earcup completely cracked upon opening delivery box",
        "photo_evidence_count": 2,
        "customer_tenure_years": 3,
        "is_fraud_flagged": false
      },
      "classification": {
        "claim_category": "replacement",
        "urgency": "high",
        "policy_applicable": "Standard Damaged Goods 30-Day Policy",
        "requires_warehouse_lookup": true,
        "summary": "Customer received cracked headphones on arrival."
      }
    }
  },
  {
    "input_set_id": 2,
    "description": "Happy path scenario",
    "inputs": {
      "claim": {
        "claim_id": "CLM-99410",
        "order_id": "ORD-99410",
        "customer_id": "CUST-1020",
        "claim_type": "missing_package",
        "product_description": "USB-C Fast Charging Cable 2M",
        "incident_details": "Tracking says delivered but never arrived in mailbox",
        "photo_evidence_count": 0,
        "customer_tenure_years": 5,
        "is_fraud_flagged": false
      },
      "classification": {
        "claim_category": "refund",
        "urgency": "normal",
        "policy_applicable": "Lost in Transit 14-Day Policy",
        "requires_warehouse_lookup": true,
        "summary": "Customer package marked delivered but missing."
      }
    }
  },
  {
    "input_set_id": 3,
    "description": "Edge case scenario",
    "inputs": {
      "claim": {
        "claim_id": "CLM-00381",
        "order_id": "ORD-00381",
        "customer_id": "CUST-9901",
        "claim_type": "wrong_item_received",
        "product_description": "Mechanical Gaming Keyboard RGB",
        "incident_details": "Received a box containing a Bluetooth mouse instead of keyboard",
        "photo_evidence_count": 3,
        "customer_tenure_years": 1,
        "is_fraud_flagged": false
      },
      "classification": {
        "claim_category": "replacement",
        "urgency": "urgent",
        "policy_applicable": "Wrong Fulfillment 48-Hour Return Policy",
        "requires_warehouse_lookup": true,
        "summary": "Customer received incorrect product variant."
      }
    }
  }
]""")
results = []
summary = {
    "overall_passed": False,
    "file_patched": True,
    "syntax_valid": True,
    "input_set_results": [],
    "verification_rationale": "Execution initialized."
}

def _coerce_arg(val, hint, target_mod=None):
    """Dynamically coerces input values to expected parameter type annotations."""
    if val is None:
        return None

    # If hint is string (from __future__ import annotations), resolve against module
    if isinstance(hint, str):
        if target_mod and hasattr(target_mod, hint):
            hint = getattr(target_mod, hint)
        else:
            for m in list(sys.modules.values()):
                if hasattr(m, hint):
                    candidate = getattr(m, hint)
                    if isinstance(candidate, type):
                        hint = candidate
                        break

    origin = typing.get_origin(hint)
    args = typing.get_args(hint)

    # Handle Optional / Union[T, None]
    if origin is typing.Union:
        non_none = [a for a in args if a is not type(None)]
        if non_none:
            hint = non_none[0]
            origin = typing.get_origin(hint)
            args = typing.get_args(hint)

    # Coerce dict -> Pydantic Model / Dataclass / Custom Class
    if isinstance(val, dict):
        if isinstance(hint, type) and hasattr(hint, "model_validate"):
            return hint.model_validate(val)
        elif isinstance(hint, type) and hasattr(hint, "__annotations__"):
            try:
                return hint(**val)
            except Exception:
                pass
        elif callable(hint) and hint not in (dict, typing.Any, inspect.Parameter.empty):
            try:
                return hint(**val)
            except Exception:
                pass
        return val

    # Coerce list of dicts -> List[Pydantic Model]
    elif isinstance(val, list):
        if origin is list and args:
            item_t = args[0]
            if isinstance(item_t, str) and target_mod and hasattr(target_mod, item_t):
                item_t = getattr(target_mod, item_t)
            if isinstance(item_t, type) and hasattr(item_t, "model_validate"):
                return [item_t.model_validate(x) if isinstance(x, dict) else x for x in val]
            elif callable(item_t) and item_t not in (dict, typing.Any):
                return [item_t(**x) if isinstance(x, dict) else x for x in val]
        return val

    return val

def _find_target_target(mod, target_name):
    """Intelligently resolves target callable function OR Pydantic BaseModel class."""
    # 1. Exact attribute match
    if hasattr(mod, target_name):
        obj = getattr(mod, target_name)
        if callable(obj):
            return obj, target_name, inspect.isclass(obj)

    # 2. Token overlap match (e.g. compliance_reasoning_span -> ComplianceReasoningResult)
    ignore = {"span", "activity", "tool", "step", "agent", "task", "workflow", "fn", "function"}
    target_tokens = set(target_name.lower().split("_")) - ignore

    candidates = []
    for name in dir(mod):
        if not name.startswith("_"):
            obj = getattr(mod, name)
            if callable(obj) and getattr(obj, "__module__", "") == mod.__name__:
                cand_tokens = set(name.lower().split("_")) - ignore
                overlap = len(target_tokens & cand_tokens)
                if overlap > 0:
                    candidates.append((overlap, name, obj, inspect.isclass(obj)))

    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][2], candidates[0][1], candidates[0][3]

    # 3. If module only contains classes (e.g. models.py / schemas.py), find primary BaseModel
    for name in dir(mod):
        if not name.startswith("_"):
            obj = getattr(mod, name)
            if inspect.isclass(obj) and getattr(obj, "__module__", "") == mod.__name__:
                try:
                    from pydantic import BaseModel
                    if issubclass(obj, BaseModel):
                        return obj, name, True
                except Exception:
                    pass

    # 4. Fallback: first public callable
    for name in dir(mod):
        if not name.startswith("_"):
            obj = getattr(mod, name)
            if callable(obj):
                return obj, name, inspect.isclass(obj)

    raise RuntimeError(f"No callable function or Pydantic model found for '{target_name}' in module '{mod.__name__}'")

try:
    mod = importlib.import_module("examples.ecommerce_claims.activities")
    target_obj, resolved_name, is_class = _find_target_target(mod, "verify_order_and_inventory_tools")
    print(f"[TEST HARNESS] Loaded: {module_path}.{resolved_name} (is_class={is_class})")

    # If inputs are nested under span name, unwrap them
    scenario_list = test_inputs
    if isinstance(test_inputs, dict):
        for k, v in test_inputs.items():
            if isinstance(v, list):
                scenario_list = v
                break

    for scenario in scenario_list:
        sid = scenario.get("input_set_id", len(results) + 1)
        desc = scenario.get("description", f"Scenario {sid}")
        raw_inputs = scenario.get("inputs", {})

        try:
            active_target = target_obj
            active_is_class = is_class

            # If target is a Model class but raw_inputs has activity params (like 'claim'), resolve to activities module
            if active_is_class and hasattr(active_target, "model_fields"):
                model_keys = set(active_target.model_fields.keys())
                input_keys = set(raw_inputs.keys())
                if not (input_keys & model_keys) and any(k in input_keys for k in ["claim", "order_id", "customer_id", "classification", "tools"]):
                    try:
                        act_mod = importlib.import_module("examples.ecommerce_claims.activities".replace("models", "activities"))
                        act_fn, act_name, _ = _find_target_target(act_mod, "verify_order_and_inventory_tools")
                        if callable(act_fn) and not inspect.isclass(act_fn):
                            active_target = act_fn
                            active_is_class = False
                            print(f"[TEST HARNESS] Delegated execution to activity function: examples.ecommerce_claims.activities.{act_name}")
                    except Exception as del_err:
                        pass

            if active_is_class:
                # Target is a Pydantic Model (e.g. in models.py)
                kwargs = raw_inputs
                if len(raw_inputs) == 1 and isinstance(list(raw_inputs.values())[0], dict):
                    # Unwrap if wrapped under parameter key
                    kwargs = list(raw_inputs.values())[0]

                if hasattr(active_target, "model_validate"):
                    result = active_target.model_validate(kwargs)
                else:
                    result = active_target(**kwargs)
            else:
                # Target is a Function / Activity
                try:
                    hints = typing.get_type_hints(active_target)
                except Exception:
                    hints = {}

                sig = inspect.signature(active_target)
                target_mod = inspect.getmodule(active_target) or mod
                kwargs = {}
                for p_name, param in sig.parameters.items():
                    hint = hints.get(p_name, param.annotation)
                    if p_name in raw_inputs:
                        kwargs[p_name] = _coerce_arg(raw_inputs[p_name], hint, target_mod)
                    elif len(raw_inputs) == 1 and isinstance(list(raw_inputs.values())[0], dict) and p_name in list(raw_inputs.values())[0]:
                        kwargs[p_name] = _coerce_arg(list(raw_inputs.values())[0][p_name], hint, target_mod)
                    elif len(raw_inputs) == 1 and param.annotation not in (inspect.Parameter.empty, typing.Any):
                        kwargs[p_name] = _coerce_arg(list(raw_inputs.values())[0], hint, target_mod)
                    elif param.default is not inspect.Parameter.empty:
                        kwargs[p_name] = param.default

                is_coro = inspect.iscoroutinefunction(active_target)
                if is_coro:
                    result = asyncio.run(active_target(**kwargs))
                else:
                    result = active_target(**kwargs)

            # Convert return models for clean serialization
            if hasattr(result, "model_dump"):
                ret_val = result.model_dump()
            elif hasattr(result, "dict"):
                ret_val = result.dict()
            elif isinstance(result, list):
                ret_val = [x.model_dump() if hasattr(x, "model_dump") else str(x) for x in result]
            else:
                ret_val = str(result)[:500]

            results.append({
                "input_set_id": sid,
                "description": desc,
                "passed": True,
                "error": None,
                "return_value": ret_val
            })
            print(f"  [PASS] Scenario {sid}: {desc}")

        except Exception as exc:
            tb = traceback.format_exc()
            results.append({
                "input_set_id": sid,
                "description": desc,
                "passed": False,
                "error": str(exc),
                "return_value": None
            })
            print(f"  [FAIL] Scenario {sid}: {desc} — {exc}")

    passed_count = sum(1 for r in results if r["passed"])
    overall = (passed_count == len(results)) and len(results) > 0

    summary = {
        "overall_passed": overall,
        "file_patched": True,
        "syntax_valid": True,
        "input_set_results": results,
        "verification_rationale": f"Deterministic dynamic harness: {passed_count}/{len(results)} scenarios passed successfully."
    }

except Exception as global_err:
    tb = traceback.format_exc()
    print(f"[HARNESS ERROR] {global_err}\n{tb}")
    summary = {
        "overall_passed": False,
        "file_patched": True,
        "syntax_valid": False,
        "input_set_results": results,
        "verification_rationale": f"Harness setup error: {global_err}"
    }

print("")
print("```json verification_summary")
print(json.dumps(summary, indent=2, default=str))
print("```")


STEP 3 — EXECUTE TESTS & RETURN VERDICT:
- Use your shell tool to run: `uv run python _vibe_test_harness.py`
- If all 3 scenarios PASS: Output your final response and the structured verification JSON block immediately.
- If any scenario FAILS: Read the traceback, edit `src/examples/ecommerce_claims/activities.py` to fix the bug, re-run `uv run python _vibe_test_harness.py`, and return the verdict.

STEP 4 — RETURN FINAL VERDICT:
At the very end of your final response, output the JSON block with the verification summary:
```json verification_summary
{
  "overall_passed": true,
  "file_patched": "src/examples/ecommerce_claims/activities.py",
  "syntax_valid": true,
  "input_set_results": [
    {
      "input_set_id": 1,
      "description": "Trace failure scenario",
      "passed": true,
      "error": null,
      "return_value": "Execution output summary"
    },
    {
      "input_set_id": 2,
      "description": "Happy path scenario",
      "passed": true,
      "error": null,
      "return_value": "Execution output summary"
    },
    {
      "input_set_id": 3,
      "description": "Edge case scenario",
      "passed": true,
      "error": null,
      "return_value": "Execution output summary"
    }
  ],
  "verification_rationale": "Autonomous Vibe verification: all scenarios verified successfully."
}
```
```
