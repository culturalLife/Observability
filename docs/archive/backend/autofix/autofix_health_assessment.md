# Auto-Fix Pipeline — Health Assessment

> **Question:** Is the Trace-Hydrated Replay fix a solid general improvement?  
> **Answer:** Yes, but it's a fix for **one layer** of a multi-layer problem. Below is where each failure class lives, which ones we now handle well, and which ones still bite.

---

## The Pipeline Has 5 Failure Layers

```
┌─────────────────────────────────────────────────────────────────┐
│ Layer 1: DIAGNOSIS                                              │
│   MistralRemediationAgent → root cause + verbal fix             │
│                                                                 │
│ Layer 2: SCENARIO GENERATION                                    │
│   CodestralCodebaseAgent → 3 Pydantic test inputs               │
│   ← Trace-Hydrated Replay fix lives HERE ←                     │
│                                                                 │
│ Layer 3: PATCH APPLICATION                                      │
│   Vibe CLI Agent 1 → reads diagnosis, applies code patch        │
│                                                                 │
│ Layer 4: TEST EXECUTION                                         │
│   Deterministic harness → runs 3 scenarios in sandbox           │
│                                                                 │
│ Layer 5: VERDICT & COMMIT                                       │
│   Parse results → retry on failure → commit to dev on success   │
└─────────────────────────────────────────────────────────────────┘
```

---

## Layer-by-Layer Breakdown

### Layer 1: Diagnosis (MistralRemediationAgent)
**Status: Generally solid, but opaque**

| What works | What doesn't |
|---|---|
| Telemetry-grounded diagnosis from eval scorecard | No codebase access — can't see the actual broken code |
| Verbal fix is usually directionally correct | Diagnosis is sometimes too generic ("anomaly detected") |
| `patch_type` classification is useful | If this agent fails, fallback extracts from `prerequisites` — loses nuance |

**Fix quality:** The diagnosis agent is a *summarizer*, not a *debugger*. It tells Vibe "what to fix" in English. When the eval scorecard is detailed, the diagnosis is good. When it's vague, the whole pipeline drifts.

---

### Layer 2: Scenario Generation (CodestralCodebaseAgent) ← **Trace-Hydrated Replay fixes this**
**Status: Was the #1 source of false failures. Now significantly improved.**

#### Before the fix:
| Failure Pattern | Frequency | Example |
|---|---|---|
| **Hallucinated inputs** — Codestral invented random `claim_id`, `amount` values from scratch | Very common | `"claim_id": null`, `"amount": "some_amount"` |
| **Wrong parameter names** — wrapped inputs under `"input"`, `"payload"` etc. | Common | `{"input": {"claim_id": "..."}}` instead of `{"claim": {"claim_id": "..."}}` |
| **Missing Pydantic fields** — skipped required BaseModel fields | Common | Missing `customer_id` on `CustomerClaimInput` |
| **Wrong enum values** — used Python enum syntax instead of string values | Occasional | `"claim_type": "ClaimType.REFUND"` instead of `"refund"` |
| **Incorrect `should_raise` on infra-only functions** | Occasional | Set `should_raise: true` for functions taking only `client: Mistral` |

#### After the fix:
| Improvement | Mechanism |
|---|---|
| **Scenario 1 uses real production payload** | `build_trace_tree_context()` extracts actual `input.*` attributes from failing span |
| **Scenarios 2 & 3 are grounded perturbations** | Prompt tells Codestral to reuse the trace schema, not invent from scratch |
| **Exact parameter binding enforced** | 8 explicit rules in system prompt with examples |
| **Enum handling documented** | Rule 5 specifies string value format |
| **Infrastructure mock rule** | Rule 7 + P0 Guard in harness auto-override `should_raise` for infra-only fns |

> [!IMPORTANT]
> **Net effect:** The scenarios are now grounded in real data. But Codestral is still an LLM — it can still hallucinate wrong `expected_fields` or misjudge `should_raise` for complex functions. The harness has defensive layers (P0 Guard, auto-repair null Pydantic params, domain-failure detection) to catch these, but they're band-aids.

---

### Layer 3: Patch Application (Vibe CLI Agent 1)
**Status: Most fragile layer. This is where most runtime failures happen.**

| Failure Pattern | Severity | Current Mitigation |
|---|---|---|
| **Vibe doesn't apply the patch** — misreads the grep/replace instruction | High | 3-attempt retry with failure feedback |
| **Vibe applies patch in wrong location** — finds the right function name in the wrong file or wrong class | Medium | `grep` + `read_file` prompt instructs precise location |
| **Vibe CLI hits max-turns** (100) before completing | Medium | Turn-limit detection marks as FAILED |
| **Vibe CLI session lock contention on Windows** | Low | `_VIBE_SESSION_LOCK` serializes all sessions |
| **Vibe applies correct fix but breaks imports/indentation** | Medium | Agent 2 catches via harness execution error |
| **Vibe CLI timeout (500s)** | Low | `proc.kill()` + failure result |

> [!WARNING]
> **The 3-attempt retry loop is the main safety net here.** When Agent 1 applies a bad patch, the failure feedback from Agent 2's test run is injected back into the root cause prompt, and Agent 1 tries again. This works ~60% of the time for simple fixes but degrades for complex multi-line patches.

---

### Layer 4: Test Execution (Deterministic Harness)
**Status: Very solid for the types of errors it can catch. Has clear scope limits.**

#### What the harness handles flawlessly:

| Error Class | Harness Capability | Confidence |
|---|---|---|
| **Function returns wrong type** (e.g., returns `str` when `dict` expected) | `expected_type` assertion | ✅ High |
| **Missing fields in return dict/Pydantic model** | `expected_fields` with `Missing expected field: X` | ✅ High |
| **Wrong field type** (e.g., `penalty` is `str` not `float`) | Field-level type check | ✅ High |
| **Wrong field value** (e.g., `status: "FAILED"` when `"SUCCESS"` expected) | `expected_value` assertion | ✅ High |
| **Enum domain matching** (e.g., `UrgencyLevel.HIGH` vs `NORMAL`) | Categorical match — any valid member passes | ✅ High |
| **Function crashes with unhandled exception** | `should_raise: false` + exception = fail | ✅ High |
| **Function should crash on bad input but doesn't** | `should_raise: true` + no exception = checked via domain-failure fallback | ✅ Medium |
| **LLM-dependent functions** (e.g., calls `client.chat.complete()`) | Auto-mock engine patches known SDK methods | ✅ Medium |
| **Async functions** (`async def` with `await`) | `asyncio.run()` + `AsyncMock` | ✅ High |
| **Pydantic model construction** (`model_validate()`) | `_coerce_arg` + auto-repair null params | ✅ High |
| **`bool False` as domain failure** | Explicit `ret_val is False` check | ✅ High |

#### What the harness CANNOT catch:

| Gap | Why |
|---|---|
| **Semantic correctness** — function returns `{"status": "SUCCESS", "amount": 0.0}` but amount should be `150.0` | Harness only checks type/presence, not business logic correctness |
| **Side effects** — function should have written to DB / sent email / emitted event | Harness mocks all I/O; can't verify real side effects |
| **Multi-step workflow behavior** — the fix works for this function in isolation but breaks the downstream consumer | Harness tests one function at a time, not the workflow chain |
| **Concurrency issues** — race conditions, deadlocks | Single-threaded execution in harness |
| **Performance regressions** — fix works but is O(n²) now | No performance assertions |
| **Cloud agent instruction fixes** (`PROMPT_INSTRUCTION_FIX`) | Routed to `AgentConversationVerifier` which has no retry loop and surface-level assertions only |

---

### Layer 5: Verdict & Commit
**Status: Works correctly for the single-error path. Batch path is weak.**

| Feature | Single-Error Path | Batch Path |
|---|---|---|
| Structured JSON from harness on disk | ✅ `_vibe_test_results.json` | ❌ Free-text stdout parsing |
| Ephemeral sandbox | ✅ Sandbox copy → verified file copied back | ❌ Runs in real repo |
| Retry on failure | ✅ Up to 3 attempts with feedback | ❌ None |
| Turn-limit detection | ✅ Marks as FAILED | ❌ Not checked |
| Stale results cleanup | ✅ Before Agent 1 AND Agent 2 | ❌ Not cleaned |
| Auto-commit to dev | ✅ Only on pass | ✅ Only on pass |

---

## Summary: What We Handle Well vs. What Still Breaks

### ✅ Reliably handles now (post Trace-Hydrated Replay):

1. **`CODE_LOGIC_FIX` on pure Python functions** — functions that take Pydantic inputs, do computation, return Pydantic outputs. The full pipeline (diagnosis → scenario generation → patch → test) works end-to-end for these.
2. **`SCHEMA_VALIDATION_FIX`** — wrong field types, missing fields, enum mismatches. The harness catches these deterministically.
3. **Functions with LLM dependencies** — the auto-mock engine handles `mistralai`, `openai` SDK calls cleanly.
4. **Async workflow activities** — `@workflows.activity` decorated async functions.
5. **Edge-case `should_raise` scenarios** — P0 Guard prevents impossible scenarios, domain-failure detection catches graceful error returns.

### ⚠️ Works sometimes (depends on Vibe + LLM quality):

1. **Complex multi-line patches** — Vibe sometimes misapplies the patch location or breaks indentation. Retry loop catches ~60%.
2. **Functions with complex mocking needs** — beyond LLM/HTTP (e.g., custom database ORMs, file system dependencies). Auto-mock only covers known patterns.
3. **Batch fixes** — no retry, no sandbox, no structured verification. Essentially one-shot best-effort.

### ❌ Does not reliably handle:

1. **`PROMPT_INSTRUCTION_FIX`** — cloud agent instruction patches. `AgentConversationVerifier` has no retry and surface-level assertions.
2. **Multi-file fixes** — pipeline assumes single `target_file`.
3. **Semantic correctness** — "the function runs without crashing" ≠ "the function produces the right business answer".
4. **Workflow-level regressions** — fix in isolation may break downstream.

---

## Is the Trace-Hydrated Replay fix "okay-ish general"?

**It's better than "okay-ish" — it's the right architectural fix for Layer 2.** Before this change, Codestral was flying blind, inventing test inputs from nothing. Now it has real production data to ground its scenarios.

But the pipeline's reliability is still bottlenecked by **Layer 3 (Vibe CLI patch application)** — the most non-deterministic step. No amount of perfect test scenarios helps if the code patch itself is wrong. That's where the 3-attempt retry loop is the critical safety net.

### If you want to improve testing confidence further:

| Priority | Improvement | Layer |
|---|---|---|
| 🔴 High | Add retry loop + deterministic harness to batch path (Gaps 1-2-3 from audit) | Layer 5 |
| 🔴 High | Add retry loop to `AgentConversationVerifier` | Layer 3/4 |
| 🟡 Medium | Add `expected_value` assertions for key business fields in Scenario 1 (not just type checks) | Layer 2 |
| 🟡 Medium | Run the full workflow (not just the single function) as a post-verification smoke test | Layer 4 |
| 🟢 Low | Fix batch `successful_count` to check `verification_passed` (Gap 9) | Layer 5 |
| 🟢 Low | Fix timeout message inconsistency (Gap 8) | Layer 5 |
