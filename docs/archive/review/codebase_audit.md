# Codebase Audit — Mistral Observability Workflow Reliability

> Scope: `backend/app/` (Python, FastAPI) · `scratch/` · `backend/tests/`
> Date: 2026-09-15

---

## Phase 1 — Workflow & Dependency Mapping

### Core Execution Flows

```
                         ┌────────────────────────────────────────────────┐
                         │              FastAPI Gateway                    │
                         │  /api/v1/router.py → 13 route modules          │
                         └────────────────────────────────────────────────┘
                                           │
          ┌────────────────────────────────┼───────────────────────────────┐
          │                               │                               │
   ┌──────▼──────┐                ┌───────▼──────┐               ┌───────▼──────┐
   │  Overview   │                │  Evaluations │               │   Tokens      │
   │  Pipeline   │                │  + Auto-Fix  │               │   Pipeline    │
   └──────┬──────┘                └───────┬──────┘               └───────┬──────┘
          │                               │                               │
    overview_service                trace_eval_service            token_agent_service
    ├─ fetch_traces_raw              ├─ scan_and_remediate          ├─ run_all_token_detectors
    ├─ get_spark() [Spark]           ├─ group_spans_by_execution_id ├─ resolve_and_evaluate_token_deep_dive
    └─ compute_overview [Spark]      ├─ _detect_latency_anomalies   └─ generate_workflow_bulk_diagnosis
                                     ├─ get_judges_list / evaluate
                                     ├─ run_all_token_detectors
                                     ├─ generate_remediation_card
                                     └─ synthesize_agent_remediation (via codestral_service)

   GitOps Auto-Fix Pipeline (5 Stages):
   gitops.py routes → gitops_service.py
     Stage 1: propose_autofix → codestral_service (CodestralScenarioGenerationAgent)
     Stage 2: vibe-verify → vibe_verification_service.VibeVerificationEngine
                            → (for ag_* agents) agent_verification_service.AgentConversationVerifier
     Stage 3: apply-fix → gitops_service.apply_fix
     Stage 4: create-pr → gitops_service.create_pr_for_fix (GitHub API)
     Stage 5: history → autofix_history_service

   Token → Auto-Fix Bridge:
   tokens.py /auto-fix endpoint
     → resolve_and_evaluate_token_deep_dive
     → synthesize prerequisites (TokenEfficiencyAgent verdict)
     → TokenAutoFixBridgeResponse (redirects UI to /evaluations?source=token_efficiency)
```

### Service Dependency Graph

| Service | Imports From | Called By |
|---|---|---|
| `trace_eval_service` | `codestral_service`, `judge_service`, `token_agent_service`, `overview_service`, `trace_service`, `spark.pipeline` | `evaluations.py` route |
| `codestral_service` | `mistral.client`, `local_code_reader` | `trace_eval_service`, `vibe_verification_service`, `lifespan.py` |
| `vibe_verification_service` | `codestral_service`, `agent_verification_service`, `vibe_session_tailer` | `gitops.py` route |
| `agent_verification_service` | `mistral.client` (lazy) | `vibe_verification_service` |
| `overview_service` | `spark.session`, `spark.pipeline`, `mistral.observability` | `traces.py`, `trace_eval_service` |
| `token_agent_service` | `mistral.observability`, `mistral.client` (lazy) | `tokens.py`, `trace_eval_service`, `spans_cache` |
| `spans_cache` | `mistral.observability`, `trace_service` | `tokens.py` route ONLY |
| `judge_service` | `mistral.judges`, `custom_judge_storage`, `multi_provider_eval_service` | `trace_eval_service`, `judges.py` route |
| `gitops_service` | `fix_agent_service`, `vibe_verification_service` | `gitops.py` route, `tokens.py` route |

---

## Phase 2 — Redundancy & Dead Code Identification

### 2.1 Dead Code (Never Called)

#### `require_api_key()` — [`config.py` L88](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/core/config.py#L88-L95)

**Classification:** Dead Code

- Defined as a utility to raise `ValueError` if `MISTRAL_API_KEY` is not set.
- **Zero callers** across the entire `app/` tree. All services call `get_mistral_client()` directly, which handles missing-key errors internally.
- **Safety:** Safe to delete. The guard is already duplicated inside `mistral/client.py`.

---

#### `DEFAULT_DAYS_BACK` config constant — [`config.py` L57](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/core/config.py#L57)

**Classification:** Dead Code

- Declared as `int = int(os.getenv("DEFAULT_DAYS_BACK", "30"))`.
- **Zero references** outside of its own declaration line. `overview_service` uses a hardcoded 30-day window directly.
- **Safety:** Safe to delete.

---

#### `MISTRAL_GITHUB_CONNECTOR_ID` config constant — [`config.py` L64](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/core/config.py#L64)

**Classification:** Dead Code (Abandoned Feature Placeholder)

- Declared and defaulted to a hardcoded UUID `019d8b52-6f1c-72db-97bf-7284f2bf5ead`.
- **Zero references** in any service or route. No connector integration is wired.
- **Safety:** Safe to delete. Was likely scaffolded for a Mistral GitHub Connector integration that was never built.

---

#### `MISTRAL_FIX_AGENT_ID` config constant — [`config.py` L66](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/core/config.py#L66)

**Classification:** Dead Code (Abandoned Config)

- Declared as `str = _clean(os.getenv("MISTRAL_FIX_AGENT_ID"))`.
- **Zero references** in any service or route. The actual fix agents are registered via `CODESTRAL_AGENT_ID` and `REMEDIATION_AGENT_ID`.
- **Safety:** Safe to delete. This was likely an early naming for the fix agent that got renamed.

---

#### `verbose: bool` parameter in `scan_and_remediate_trace_batch()` — [`trace_eval_service.py` L618](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/trace_eval_service.py#L618)

**Classification:** Dead Code (unused parameter)

- The function signature declares `verbose: bool = True` but the parameter is **never read** anywhere in the 470-line function body. Every `log.info` call is unconditional.
- The `BatchEvaluationRequest` Pydantic model in `evaluations.py` has no `verbose` field, so the parameter can never be set by callers via the API.
- **Safety:** Safe to remove from the signature.

---

#### `scratch/activities_copy.py` and the entire `scratch/` directory

**Classification:** Dead Code (Developer Scratch Files)

- 55 files — all are one-off debug/test scripts (`test_*.py`, `debug_*.py`, `phase0_*.py`, `verify_*.py`).
- None are imported by any `app/` module.
- **Safety:** No production impact. These should be gitignored or cleaned up before a release build but are harmless.

---

### 2.2 Duplicate Logic

#### Duplicate `import inspect` at module top and inside harness string — [`vibe_verification_service.py` L40 and L249](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/vibe_verification_service.py#L40)

**Classification:** Duplicate Import (benign but misleading)

- `import inspect` appears at L40 (module scope) AND at L249 inside a triple-quoted f-string harness template that gets written to disk as a Python script.
- The L249 one is **intentional** — it's code-inside-a-string. The L40 one is the live import used by `_detect_io_patterns`, `_find_target_target`, etc. This is **not** a bug, but it confuses static analysers and `grep` tools.
- **Action:** No deletion needed, but add a comment at L249 to mark it as inside the harness template string.

---

#### `_validate_expected_outcome` — two versions with divergent logic — [`vibe_verification_service.py` L90 vs. L1492](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/vibe_verification_service.py#L90)

**Classification:** Duplicate Logic (diverged versions — HIGH RISK)

- **L90 (module-level):** Used by the in-process `VibeVerificationEngine` (non-Vibe path).
  - Checks `item.get("status") == "FAILED"` (exact, case-sensitive).
  - Does NOT check the `"FAILURE"` variant.
  - Only checks `list` and `dict` domain failures, not `str`.

- **L1492 (harness string copy, written to `_vibe_test_harness_utils.py`):** Used when Vibe CLI runs the sandbox harness.
  - Checks `str(...).upper() in ("FAILED", "FAILURE")` (case-insensitive, also catches `"FAILURE"`).
  - Also handles `str` return values with embedded status strings.

> [!WARNING]
> These two implementations are **functionally diverged**. Edge case scenarios that expect a domain failure response may pass in the Vibe sandbox path but fail in the non-Vibe in-process path (or vice versa), producing non-deterministic verification results depending on which code path is active.

**Action:** The module-level function at L90 should be updated to match the more robust harness version (case-insensitive, FAILURE alias, str handling).

---

#### Duplicate `walk_tree` logic — [`tokens.py` L145 private fn](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/api/v1/routes/tokens.py#L145)

**Classification:** Duplicate Logic (private, route-layer utility in wrong place)

- `_walk_tree()` is defined as a module-level function inside the route file `tokens.py`.
- Tree-walking logic of the same shape also exists in `token_agent_service.py` (the service layer owns the `TraceTokenDeepDiveResponse` tree).
- **Hidden Dependency Risk:** It uses `getattr(node, "children", [])` to traverse — if the tree schema changes in the service, `_walk_tree` silently stops working (no type safety).
- **Action:** Move `_walk_tree` to `token_agent_service.py` and export it, so the route just calls the shared helper.

---

#### `USER_REQUEST` / `SYSTEM_PROMPT` keys duplicated in judge prompt — [`trace_eval_service.py` L757-L762](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/trace_eval_service.py#L757)

**Classification:** Duplicate Logic (cosmetic but inflates token spend)

- Inside `scan_and_remediate_trace_batch`, the user message to judges contains:
  - `f"USER_REQUEST:\n{prereqs.get('workflow_objective')}"` — L761
  - `f"SYSTEM_PROMPT:\n{prereqs.get('workflow_objective')}"` — L762
- Both are assigned **the same value** (`workflow_objective`). This is clearly a copy-paste artefact.
- `SYSTEM_PROMPT` key is wrong — `workflow_objective` is not a system prompt. This confuses the judge model.
- **Token cost:** Each duplicate sends `workflow_objective` twice (potentially hundreds of tokens) across every span of every trace in every batch run.
- **Action:** Remove the duplicate `SYSTEM_PROMPT` key, or replace it with the correct prereq key if one exists.

---

### 2.3 Compatibility Shims (Migration Debt)

#### `app/core/llm_providers.py` — shim re-exporting `app.catalog.llm_providers`

**Classification:** Migration Debt (shim kept alive)

- File is a `from app.catalog.llm_providers import *` wildcard.
- **Still imported by 3 active files:** `routes/judges.py`, `services/judge_service.py`, `services/multi_provider_eval_service.py`.
- **Safety:** The shim itself is safe. The action is to update those 3 importers to use `app.catalog.llm_providers` directly and then delete the shim.

---

#### `app/core/pricing.py` — shim re-exporting `app.catalog.pricing`

**Classification:** Migration Debt (shim kept alive)

- Re-exports `PricingRate`, `PricingCatalog`, `load_pricing_catalog`, `get_pricing_catalog`.
- **Imported by 1 file:** `tests/test_token_agent_service.py`.
- Production routes (`tokens.py`) already correctly import from `app.catalog.pricing` directly.
- **Action:** Update the test import and delete the shim.

---

### 2.4 Abandoned Config Keys

| Key | File | Zero Callers | Notes |
|---|---|---|---|
| `require_api_key()` | `config.py:88` | ✅ | Safe delete |
| `DEFAULT_DAYS_BACK` | `config.py:57` | ✅ | Safe delete |
| `MISTRAL_GITHUB_CONNECTOR_ID` | `config.py:64` | ✅ | Unbuilt connector |
| `MISTRAL_FIX_AGENT_ID` | `config.py:66` | ✅ | Superseded by `CODESTRAL_AGENT_ID` |

---

## Phase 3 — Verification & Safety Check

### For every proposed change:

#### ✅ Safe Deletions (no hidden dependencies)

| Item | Verification Method | Result |
|---|---|---|
| `require_api_key()` | `grep -r "require_api_key"` across entire `backend/` | 0 callers |
| `DEFAULT_DAYS_BACK` | `grep -r "DEFAULT_DAYS_BACK"` across entire `backend/` | 0 callers |
| `MISTRAL_GITHUB_CONNECTOR_ID` | `grep -r "MISTRAL_GITHUB_CONNECTOR_ID"` across `backend/app/` | 0 callers (only defined in config.py) |
| `MISTRAL_FIX_AGENT_ID` | `grep -r "MISTRAL_FIX_AGENT_ID"` across `backend/app/` | 0 callers |
| `verbose: bool` param | `Select-String "verbose"` in `trace_eval_service.py` | Only appears in signature, never read |

---

#### ⚠️ Medium-Risk Changes (test before deploy)

| Item | Risk | Mitigation |
|---|---|---|
| Delete `app/core/llm_providers.py` shim | Import errors in `judges.py`, `judge_service.py`, `multi_provider_eval_service.py` | Update all 3 importers first, verify `pytest tests/` passes |
| Delete `app/core/pricing.py` shim | Import error in `tests/test_token_agent_service.py` | Update the test import first |
| Move `_walk_tree` to `token_agent_service.py` | Route file would import from service | Straightforward refactor, add type annotation |
| Remove duplicate `SYSTEM_PROMPT` judge key | May change LLM judge reasoning subtly | Run a judge evaluation before and after; scores should be identical or improve |

---

#### 🔴 High-Risk / Requires Careful Patching

| Item | Risk | Required Action |
|---|---|---|
| Sync `_validate_expected_outcome` at L90 with harness version at L1492 | Changing L90 could alter in-process verification results | 1. Update L90 to add case-insensitive FAILED/FAILURE check and `str` handling. 2. Run `tests/test_vibe_verification_service.py`. 3. Manually test one verify-fix flow end-to-end via the UI. |

---

## Refactoring Action Plan (Priority Order)

### P1 — Immediate, Zero-Risk (15 min)

1. **Delete 4 dead config constants** from [`config.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/core/config.py): `require_api_key`, `DEFAULT_DAYS_BACK`, `MISTRAL_GITHUB_CONNECTOR_ID`, `MISTRAL_FIX_AGENT_ID`.
2. **Remove `verbose: bool` parameter** from `scan_and_remediate_trace_batch()` in [`trace_eval_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/trace_eval_service.py).
3. **Remove duplicate `SYSTEM_PROMPT` key** from the judge prompt at L762 in [`trace_eval_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/trace_eval_service.py). This directly reduces token spend on every batch evaluation run.

### P2 — Low-Risk Refactor (30 min)

4. **Migrate 3 importers off the `app.core.llm_providers` shim** → update `judges.py`, `judge_service.py`, `multi_provider_eval_service.py` to `from app.catalog.llm_providers import ...`, then delete [`app/core/llm_providers.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/core/llm_providers.py).
5. **Migrate test import off the `app.core.pricing` shim** → update `test_token_agent_service.py` L21, then delete [`app/core/pricing.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/core/pricing.py).
6. **Move `_walk_tree`** from `tokens.py` route into `token_agent_service.py` and import it back.

### P3 — Medium-Risk Bug Fix (45 min + test)

7. **Sync `_validate_expected_outcome` at L90** of [`vibe_verification_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/vibe_verification_service.py) to match the more robust harness version: add case-insensitive `FAILED`/`FAILURE` check and `str` return value handling. Run `tests/test_vibe_verification_service.py` before and after.

### P4 — Cleanup (optional, no runtime impact)

8. **Add a comment marker** at L249 of `vibe_verification_service.py` to clarify that the `import inspect` inside the triple-quoted string is harness code, not a real import.
9. **Gitignore or archive `scratch/`** — 55 one-off dev scripts with no production impact.

---

## Token Spend Impact Estimate

Removing the duplicate `SYSTEM_PROMPT` key from the judge prompt (P1 item 3) eliminates one full copy of `workflow_objective` from every judge message. For a typical batch of 10 traces × 6 judges = 60 API calls, with `workflow_objective` averaging ~300 tokens, this saves **~18,000 tokens per batch evaluation run** at zero functionality cost.
