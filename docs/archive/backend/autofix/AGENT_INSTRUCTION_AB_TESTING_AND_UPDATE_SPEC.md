# 🚀 Engineering Plan & Specification: Mistral Agent Instruction Auto-Fix (v4.1 Hardened)

**Document Version:** 4.1-HARDENED-LEAN  
**Target Repository:** `mistralObservability/observability-auto-fix`  
**Status:** `[READY FOR IMPLEMENTATION]`  

---

## 1. Verified SDK Truths & Architecture Guardrails

1. **Full Replacement Upload:** `client.beta.agents.update(instructions=...)` requires and replaces the entire instructions string. Omitted fields (`tools`, `completion_args`) survive automatically.
2. **Conversation Tool Call Shape:** In `client.beta.conversations.start()`, tool calls return as entries in `res.outputs`:
   * `isinstance(out, FunctionCallEntry)` / `out.type == "function.call"`.
   * Tool name: `out.name`.
   * Arguments: `out.arguments` (JSON string).
   * Note: The verifier iterates through **all** entries in `outputs`.
3. **Native Rollback:** `client.beta.agents.update_version(agent_id=..., version=target_version)` is natively supported.

---

## 2. Real Telemetry Inputs (No Synthetic Fluff)

* **Input 1 (Failing Input — Mandatory):** The exact input payload from the failing OTel span that triggered the incident. Run **3 times** on both clones to test reproduction and fix consistency.
* **Inputs 2 & 3 (Historical Sanity Checks — Real Only):** Up to 2 real historical spans with `status == OK` for this `target_agent_id` from telemetry. Run **1 time** on both clones as a regression check.
* **Transparent Evidence Label:**
  * If 3 inputs exist: Label card `"Evidence: 3 real telemetry inputs"`.
  * If only the failing input exists (brand new agent): Label card `"Evidence: 1 real input (brand new agent, no historical spans)"`. Never generate fake synthetic data.

---

## 3. Surgical Composition Mechanics (Safe String Assembly)

The generator outputs:
```json
{
  "action": "REPLACE" | "INSERT_AFTER" | "APPEND",
  "target_anchor": "Exact 1-2 lines from original prompt (or null for APPEND)",
  "new_snippet": "The new constraint or rule to inject (capped at 500 chars)"
}
```

* For `REPLACE` and `INSERT_AFTER`: Requires `original.count(target_anchor) == 1`.
* Rejects if `assembled_prompt == original_prompt`.

---

## 4. The 5 Implementation Tasks

* **Task 1:** Stop premature live updates in `gitops_service.py:_propose_agent_fix()`. Record `initial_agent_version`.
* **Task 2:** Build `prompt_optimizer_service.py` with surgical find-and-replace synthesis, full-string assembly, and real telemetry input extraction.
* **Task 3:** Implement dual clone verification (`[TEMP-ORIGINAL]` vs `[TEMP-REVISED]`) in `agent_verification_service.py` with tool schema interception, hallucinated tool checks, failure reproduction checks, and `finally:` deletion. Add startup sweeper.
* **Task 4:** Add optimistic version lock (`expected_version`) and guarded rollback endpoint (`POST /api/agents/{id}/rollback`) in `agents.py`.
* **Task 5:** Build `AgentPromptFixCard.tsx` with diff viewer, "Edited (Untested)" indicator, amber banner, and integrate into `evaluations.tsx`.
