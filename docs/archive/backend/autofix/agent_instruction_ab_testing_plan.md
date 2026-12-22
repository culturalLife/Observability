# 🚀 Hardened Implementation Plan: Mistral Agent Instruction Auto-Fix (v4.1)

**Document Version:** 4.1-HARDENED-LEAN  
**Target Repository:** `mistralObservability/observability-auto-fix`  
**Status:** `[READY FOR IMPLEMENTATION]`  
**Execution Paradigm:** **Lean Verified Studio** (1 Targeted Fix, 2 Ephemeral Clones, Real Telemetry Inputs Only, Verified SDK Shapes, Guarded Rollback)  
**Workspace Specification:** [AGENT_INSTRUCTION_AB_TESTING_AND_UPDATE_SPEC.md](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/docs/backend/autofix/AGENT_INSTRUCTION_AB_TESTING_AND_UPDATE_SPEC.md)

---

## 1. Verified SDK Truths & Architecture Guardrails

From live testing against `api.mistral.ai`:
1. **Full Replacement Upload:** `client.beta.agents.update(instructions=...)` requires and replaces the entire instructions string. Omitted fields (`tools`, `completion_args`) survive automatically.
2. **Conversation Tool Call Shape:** In `client.beta.conversations.start()`, tool calls return as entries in `res.outputs`:
   * `isinstance(out, FunctionCallEntry)` / `out.type == "function.call"`.
   * Tool name: `out.name`.
   * Arguments: `out.arguments` (JSON string).
   * Note: `outputs` may contain multiple entries (e.g. text entry in `outputs[0]` followed by function call in `outputs[1]`). The verifier iterates through **all** entries.
3. **Native Rollback:** `client.beta.agents.update_version(agent_id=..., version=target_version)` is natively supported.

---

## 2. Real Telemetry Inputs (No Synthetic Fluff)

We cut synthetic and smoke inputs. Verification runs strictly on **real telemetry traces**:
* **Input 1 (Failing Input — Mandatory):** The exact input payload from the failing OTel span that triggered the incident. Run **3 times** on both clones to test reproduction and fix consistency.
* **Inputs 2 & 3 (Historical Sanity Checks — Real Only):** Up to 2 real historical spans with `status == OK` for this `target_agent_id` from telemetry. Run **1 time** on both clones as a regression check.
* **Transparent Evidence Label:**
  * If 3 inputs exist: Label card `"Evidence: 3 real telemetry inputs"`.
  * If only the failing input exists (brand new agent): Label card `"Evidence: 1 real input (brand new agent, no historical spans)"`. Never generate fake synthetic data.

---

## 3. Surgical Composition Mechanics (No Silent Replace Failures)

To prevent `replace()` from failing silently or corrupting multiple occurrences, the generator outputs:

```json
{
  "action": "REPLACE" | "INSERT_AFTER" | "APPEND",
  "target_anchor": "Exact 1-2 lines from original prompt (or null for APPEND)",
  "new_snippet": "The new constraint or rule to inject (capped at 500 chars)"
}
```

### Python Assembly Algorithm:
```python
def assemble_new_instructions(original: str, patch: dict) -> str:
    action = patch.get("action", "APPEND")
    anchor = (patch.get("target_anchor") or "").strip()
    new_text = (patch.get("new_snippet") or "").strip()

    if action == "REPLACE":
        if not anchor or original.count(anchor) != 1:
            raise ValueError(f"Target anchor must occur exactly once in prompt (found {original.count(anchor)}).")
        assembled = original.replace(anchor, new_text, 1)

    elif action == "INSERT_AFTER":
        if not anchor or original.count(anchor) != 1:
            raise ValueError(f"Target anchor must occur exactly once in prompt (found {original.count(anchor)}).")
        assembled = original.replace(anchor, f"{anchor}\n\n{new_text}", 1)

    else:  # APPEND
        assembled = f"{original.rstrip()}\n\n### Operational Rules\n- {new_text}"

    if assembled.strip() == original.strip():
        raise ValueError("Assembled prompt is identical to original; fix produced no change.")

    return assembled
```

---

## 4. End-to-End Execution Flow (5 Core Tasks)

```
1. TRIGGER: OTel incident detected (target_agent_id starts with 'ag_')
   │
2. SURGICAL GENERATION (mistral-small):
   • Returns {action, target_anchor, new_snippet}
   • Python validates anchor.count == 1, assembles full_new_instructions
   • Computes line diff for UI review
   │
3. REAL INPUT EXTRACTION:
   • Input 1: Failing span input payload
   • Inputs 2 & 3: Up to 2 successful historical spans for agent_id
   │
4. DUAL-CLONE VERIFICATION ([TEMP-ORIGINAL] vs [TEMP-REVISED]):
   • Deploy both clones retaining tools & completion_args
   • Run Input 1 (failing) 3 times on each clone:
     - Check: Was failure reproduced on Original? (e.g. 3/3 failed)
     - Check: Was failure resolved on Revised? (e.g. 0/3 failed)
   • Run Inputs 2 & 3 (1 time each) to verify no regressions
   • Tool Interception: Loop all outputs in res.outputs:
     - Assert out.name in agent_tool_names (Catch hallucinated tool names)
     - Validate out.arguments against JSON schema via jsonschema.validate()
   • Inciting Judge Run: Evaluate revised output against original triggering judge
   • finally: client.beta.agents.delete() on both clones (Zero Cloud Residue)
   │
5. HUMAN REVIEW (Frontend Studio):
   • Header: Agent Name, Model, Version, Evidence Badge (N real inputs)
   • Reproduction Pill: "Failure Reproduced on Original: Yes (3/3)"
   • Amber Banner: Triggered if revised output fails inciting judge or doesn't fix failure
   • Diff Viewer: Side-by-side prompt diff
   • Interactive Textarea: If modified, shows "Edited (Untested)"
   • Apply Button: Single click direct update with optimistic version lock
   • Post-Apply: Instant Rollback button
```

---

## 5. Detailed Task Breakdown

### Task 1: Stop Premature Live Mutation & Record Initial Version
**File:** [backend/app/services/autofix/gitops_service.py](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/autofix/gitops_service.py)  
* Delete lines 173–175 (`client.beta.agents.update(...)`).
* Extract and record `initial_agent_version = agent.version`.
* Return proposal payload without modifying production.

### Task 2: Surgical Generator & Safe Assembly
**File:** `backend/app/services/autofix/prompt_optimizer_service.py` *(New Module)*  
* Implements `synthesize_surgical_prompt_fix()`:
  * Prompts `mistral-small` for `{action, target_anchor, new_snippet}`.
  * Runs `assemble_new_instructions()` with `anchor.count == 1` validation and identical-prompt rejection.
  * Extracts real telemetry inputs (1 failing + up to 2 historical successes; zero synthetic fallback).

### Task 3: Dual Clone Verifier with Tool Schema Interception
**File:** [backend/app/services/autofix/agent_verification_service.py](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/autofix/agent_verification_service.py)  
* Implements `verify_agent_patch_duo()`:
  * Creates `[TEMP-ORIGINAL]` and `[TEMP-REVISED]`.
  * Runs Input 1 ($N=3$) and historical inputs ($N=1$).
  * Iterates through `res.outputs`:
    * If `out.type == "function.call"`:
      * Assert `out.name in registered_tool_names` (Catch hallucinated tools).
      * Validate `out.arguments` against `tool.function.parameters` JSON schema.
  * Evaluates revised output with the original inciting judge (e.g. `Tool-Call & Parameter Validity`).
  * In `finally:` deletes both temp agents.
* Adds `cleanup_stale_temp_agents()`: startup sweeper deleting any `[TEMP-` agent older than 30 mins.

### Task 4: Optimistic Version-Locked Apply & Guarded Rollback
**File:** [backend/app/api/v1/routes/agents.py](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/api/v1/routes/agents.py)  
* `PATCH /api/agents/{agent_id}`:
  * Accepts `instructions`, `expected_version`, `trace_id`.
  * Checks `live.version == expected_version`. Rejects with `409 Conflict` if modified since proposal.
  * Calls `client.beta.agents.update(instructions=full_new_instructions, version_message=f"Autofix trace={trace_id}")`.
* `POST /api/agents/{agent_id}/rollback`:
  * Accepts `target_version`, `expected_live_version`.
  * Asserts `live.version == expected_live_version` (Prevents rolling back if someone else made a subsequent edit).
  * Calls `client.beta.agents.update_version(agent_id=..., version=target_version)`.

### Task 5: Frontend Studio & Review Card
**Files:**  
* `frontend-3/src/components/autofix/AgentPromptFixCard.tsx` *(New Component)*  
* [frontend-3/src/routes/evaluations.tsx](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/frontend-3/src/routes/evaluations.tsx)  
* [frontend-3/src/api/client.ts](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/frontend-3/src/api/client.ts)  

* **UI Capabilities:**
  * Shows Agent metadata, current Version, and Real Evidence Count badge.
  * Reproduction status: `"Failure reproduced on original: Yes (3/3)"`.
  * Amber Banner: Triggered if inciting judge fails or bug persists on revised clone.
  * Side-by-side prompt diff.
  * Interactive prompt textarea with `"Edited (Untested)"` indicator when modified.
  * Apply button with optimistic concurrency check.
  * Rollback button after successful apply.
