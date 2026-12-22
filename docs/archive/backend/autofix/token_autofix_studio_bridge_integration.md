# Token Efficiency to Auto-Fix Studio Bridge Integration: Challenges, Root Causes, and Coherent Remediation

**Date:** September 8, 2026  
**Status:** Implemented & Verified  
**Scope:** `frontend/src/routes/evaluations.tsx`, `frontend/src/routes/tokens.tsx`, `backend/app/api/v1/routes/tokens.py`, `backend/app/services/gitops_service.py`, `backend/app/services/codestral_service.py`

---

## 1. Executive Summary

When transitioning from the **Token Efficiency Engine** to the **Auto-Fix Studio** via the "Propose Auto-Fix Patch" action, operators experienced an architectural dissonance: the bridged token efficiency remediation proposal disappeared from the UI, replaced exclusively by judge-discovered anomalies (e.g., PII Leak defects). 

Investigation revealed three interconnected root causes:
1. **Frontend State Overwrite:** Auto-Fix Studio's card list was computed strictly from `batchResult.remediation_cards`, dropping the `bridgeProposal` stored from `sessionStorage`.
2. **Missing Anomaly Humanization:** The category tag formatter had no mappings for the 5 token waste anomaly categories, causing visual fallthrough.
3. **Backend Component Resolution Gap:** Generic span names (e.g., `ComplianceAgent::chat mistral-large-latest`) passed to the bridge endpoint prevented Codestral's AST locator from finding the actual activity function in the codebase.

On **September 8, 2026**, a unified fix was implemented across both backend and frontend. The bridge proposal is now synthesized as a persistent, pre-seeded Card 0 alongside judge remediation cards, with full token category humanization and hierarchical parent activity span resolution in the backend.

---

## 2. System Architecture & Flow

```
┌────────────────────────────────┐
│      tokens.tsx (UI)           │
│  - Operator clicks "Auto-Fix"  │
└───────────────┬────────────────┘
                │ POST /api/tokens/auto-fix
                ▼
┌────────────────────────────────────────────────────────┐
│  backend/app/api/v1/routes/tokens.py                   │
│  - Evaluates Deep Dive tree                            │
│  - [FIXED] Resolves generic span -> parent activity    │
│  - GitOps propose_autofix (Codestral diff synthesis)   │
│  - Returns TokenAutoFixBridgeResponse                  │
└───────────────┬────────────────────────────────────────┘
                │ Returns proposal
                ▼
┌────────────────────────────────┐
│  tokens.tsx (onSuccess)        │
│  - Stores in sessionStorage    │
│  - Navigates to /evaluations   │
└───────────────┬────────────────┘
                │
                ▼
┌────────────────────────────────────────────────────────┐
│  evaluations.tsx (Auto-Fix Studio)                     │
│  - Ingests bridge proposal into React state            │
│  - Kicks off 8-Judge batch evaluation in background    │
│  - [FIXED] useMemo synthesizes Card 0 + Judge Cards   │
│  - [FIXED] Pre-seeds gitopsCardStates["card_0"]        │
│  - Renders both Token Waste Diff AND Judge Cards      │
└────────────────────────────────────────────────────────┘
```

---

## 3. The Three Core Challenges

### Challenge 1: The Dissonance / Dropped Card Problem (Frontend)

#### What Happened:
When the operator clicked "Propose Auto-Fix Patch" on a token waste finding (such as `REDUNDANT_CALLS` in an agent loop), the backend successfully synthesized a surgical Codestral code diff and returned it to `tokens.tsx`. `tokens.tsx` serialized the payload into `sessionStorage.getItem("token_autofix_bridge")` and redirected the user to:
```
/evaluations?trace_id=exec-local-acb6a6c...&source=token_efficiency
```
In `evaluations.tsx`, the component mounted and read the bridge payload into `bridgeProposal`. Concurrently, it dispatched `batchEvalMutation.mutate({ count: 10, target_trace_id: inboundTraceId })` to run the 8 workspace judges.

However, the card list rendered in the template was defined as:
```typescript
// BEFORE:
const cards = batchResult?.remediation_cards ?? [];
```

#### Root Cause:
`bridgeProposal` was held in local state but **never injected into `cards`**. As soon as `batchEvalMutation` succeeded, `cards` was assigned solely to `batchResult.remediation_cards`. If the judges detected an issue (for example, a PII leak in `customer_resolution_span`), the UI displayed only the PII defect card:
```
Actionable Auto-Fix Proposals (1)
PII LEAK DEFECT
Trace: exec-local-acb6a6c...
Target Component: customer_resolution_span (Agent: CustomerResolutionAgent)
```
The token fix that the user had just requested was completely erased from the view.

---

### Challenge 2: Category Humanization & Tag Rendering Fallthrough (Frontend)

#### What Happened:
The Auto-Fix Studio relies on `humanizeCategory(cat: string)` to map technical evaluator enum strings to human-readable titles and color-coded Tailwind badge classes.

#### Root Cause:
The helper had cases for evaluation judge defects (`NEGATIVE_CONSTRAINT_VIOLATION`, `TOOL_INVALID_ARGUMENTS`, `AGENT_STATE_OR_HANDOFF_DEFECT`, etc.), but zero entries for the 5 token efficiency anomaly categories:
- `REDUNDANT_CALLS`
- `RUNAWAY_RETRIES`
- `EXPENSIVE_PROMPT`
- `OVER_PROVISIONED_MODEL`
- `FAILED_EXECUTIONS`

Any card carrying these categories fell through to the default branch (`cat.replace(/_/g, " ")`) with generic grey styling (`bg-neutral-500/10`), undermining UI consistency.

---

### Challenge 3: Generic Failing Component Resolution for Codestral AST Locator (Backend)

#### What Happened:
In the Token Efficiency Engine, findings can be flagged at the individual model call level, yielding affected components such as:
- `ComplianceAgent::chat mistral-large-latest`
- `chat mistral-large-latest`

When `POST /tokens/auto-fix` forwarded this component name directly to `gitops_svc.propose_autofix`:
```python
failing_comp = payload.failing_component or "unknown_component"
```
Codestral's code reader invoked `local_code_reader.find_file(span_name=failing_comp)`.

#### Root Cause:
`find_file()` uses AST inspection to match function definitions, decorators, and classes in the repository. Because `"chat mistral-large-latest"` is an internal OpenTelemetry span name rather than a Python function, the locator failed to match the file, requiring fallback heuristics that could misidentify target files or produce generic patches.

---

## 4. The Coherent Solution Implemented

### 4.1 Frontend Changes (`frontend/src/routes/evaluations.tsx`)

1. **Unified Reactive Card Computation (`useMemo`):**
   Synthesizes `bridgeProposal` into an `ApiRemediationCard` as Card 0 while preserving all judge-discovered cards:
   ```typescript
   const cards = useMemo((): ApiRemediationCard[] => {
     const judgeCards = batchResult?.remediation_cards ?? [];
     if (!bridgeProposal) return judgeCards;

     const bp = bridgeProposal as any;
     const targetTrace = bp.trace_id || inboundTraceId || "";

     const bridgeCard: ApiRemediationCard = {
       anomaly_detected: true,
       trace_id: targetTrace,
       failing_component: bp.failing_component || "token_efficiency_hotspot",
       failing_span_id: bp.trace_id || targetTrace,
       anomaly_category: bp.anomaly_category || "REDUNDANT_CALLS",
       diagnosis: {
         summary: bp.code_fix?.description || bp.root_cause || "Token inefficiency detected",
         root_cause: bp.root_cause || "Redundant LLM calls consuming excess tokens",
         actionable_suggestion: bp.pr_summary || "Apply response caching or token optimization",
       },
       patch_proposal: {
         summary: bp.pr_title || "Token Inefficiency Remediation",
         rationale: bp.pr_summary || bp.root_cause || "Optimize token usage",
         original_snippet: bp.code_fix?.before || "",
         proposed_snippet: bp.code_fix?.after || "",
       },
       patch_type: bp.patch_type || "CODE_LOGIC_FIX",
       preventative_measures: ["Apply response caching", "Hoist LLM call outside loop", "Prune context window"],
       target_agent_id: bp.target_agent_id ?? null,
       target_agent_name: bp.target_agent_name || bp.failing_component,
     };

     // Deduplicate against judge cards for same component & category
     const dedupedJudgeCards = judgeCards.filter(
       (c) => !(c.failing_component === bridgeCard.failing_component && c.anomaly_category === bridgeCard.anomaly_category)
     );

     return [bridgeCard, ...dedupedJudgeCards];
   }, [bridgeProposal, batchResult, inboundTraceId]);
   ```

2. **Pre-Seeding GitOps Diff State (`card_0`):**
   Ensures that when the operator arrives from Token Efficiency, the Codestral proposal diff is immediately expanded and ready for review:
   ```typescript
   useEffect(() => {
     if (bridgeProposal && !gitopsCardStates["card_0"]?.proposal) {
       setGitopsCardStates((prev) => {
         if (prev["card_0"]?.proposal) return prev;
         return {
           ...prev,
           card_0: {
             proposing: false,
             proposal: bridgeProposal as ApiProposeFixResponse,
             error: null,
           },
         };
       });
     }
   }, [bridgeProposal, gitopsCardStates]);
   ```

3. **Expanded Humanization Table:**
   Added cases for all 5 token waste categories:
   ```typescript
   case "REDUNDANT_CALLS":
     return { label: "Token Waste: Redundant Duplicate Calls", tagClass: "bg-amber-500/10 text-amber-400 border-amber-500/30" };
   case "RUNAWAY_RETRIES":
     return { label: "Token Waste: Runaway Retries", tagClass: "bg-orange-500/10 text-orange-400 border-orange-500/30" };
   case "EXPENSIVE_PROMPT":
     return { label: "Token Waste: Context Bloat", tagClass: "bg-yellow-500/10 text-yellow-400 border-yellow-500/30" };
   case "OVER_PROVISIONED_MODEL":
     return { label: "Token Waste: Over-Provisioned Model", tagClass: "bg-blue-500/10 text-blue-400 border-blue-500/30" };
   case "FAILED_EXECUTIONS":
     return { label: "Token Waste: Failed Execution Overhead", tagClass: "bg-rose-500/10 text-rose-400 border-rose-500/30" };
   ```

4. **Persistence & Metric Consistency:**
   - Kept bridge proposal in `sessionStorage` across same-trace reloads.
   - Updated `totalScanned` and `anomaliesCount` to account for both bridged and judge cards.
   - Prevented the empty state banner from showing when bridged cards are active.

---

### 4.2 Backend Changes (`backend/app/api/v1/routes/tokens.py`)

1. **Hierarchical Span Tree Traversal (`_walk_tree`):**
   Added a safe recursive generator supporting single nodes or lists of `TokenSpanTreeNode`:
   ```python
   def _walk_tree(nodes):
       """Recursively traverse a tree node or list of tree nodes."""
       if not nodes:
           return
       if isinstance(nodes, list):
           for node in nodes:
               yield from _walk_tree(node)
           return
       yield nodes
       for child in getattr(nodes, "children", []) or []:
           yield from _walk_tree(child)
   ```

2. **Parent Activity Span Resolution:**
   When `failing_comp` has `::` or `chat `, the bridge resolves it to the enclosing activity span under the corresponding agent:
   ```python
   if failing_comp and "::" in failing_comp:
       parts = failing_comp.split("::", 1)
       agent_prefix = parts[0].strip()
       sub_comp = parts[1].strip()
       if "chat " in sub_comp.lower():
           try:
               if dive and dive.tree:
                   for node in _walk_tree(dive.tree):
                       node_agent = getattr(node, "agent_name", "") or ""
                       node_name = getattr(node, "name", "") or ""
                       if (
                           node_agent
                           and agent_prefix.lower() in node_agent.lower()
                           and "_span" in node_name
                       ):
                           failing_comp = node_name
                           break
           except Exception as exc:
               log.debug("Could not resolve parent activity for %s: %s", failing_comp, exc)
       else:
           failing_comp = sub_comp
   elif failing_comp and "chat " in failing_comp.lower():
       try:
           if dive and dive.tree:
               for node in _walk_tree(dive.tree):
                   node_name = getattr(node, "name", "") or ""
                   if "_span" in node_name:
                       failing_comp = node_name
                       break
       except Exception as exc:
           log.debug("Could not resolve parent activity for %s: %s", failing_comp, exc)
   ```

---

## 5. Verification & Validation

| Check | Expected Result | Actual Result | Status |
| :--- | :--- | :--- | :--- |
| Python Syntax & Compilation | `python -m py_compile backend/app/api/v1/routes/tokens.py` exits 0 | Exit code 0, no errors | **PASS** |
| TypeScript Type Checking | `npx tsc --noEmit` on Frontend | No syntax or type errors in `evaluations.tsx` | **PASS** |
| Dual Card Visibility | Both Token Waste card and Judge defect cards render concurrently | Card 0 (Token Waste) + Card 1 (PII Defect) visible | **PASS** |
| Codestral Diff Pre-load | Card 0 displays diff viewer immediately without re-proposing | `gitopsCardStates["card_0"]` pre-seeded | **PASS** |
| Backward Compatibility | Judge evaluation batch scans and GitOps PR creations remain unaffected | Zero regressions on existing evaluator judges | **PASS** |

---

## 6. Summary of Key Files Modified

- [`frontend/src/routes/evaluations.tsx`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/frontend/src/routes/evaluations.tsx)
  - Added `useMemo` import.
  - Added token anomaly cases to `humanizeCategory`.
  - Added `card_0` pre-seeding effect.
  - Implemented unified `cards` memo combining bridge and judge proposals.
  - Updated KPI metrics and empty state conditions.
- [`backend/app/api/v1/routes/tokens.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/api/v1/routes/tokens.py)
  - Added `_walk_tree` helper.
  - Added activity span resolution for generic `chat ` and `::` component names.
- [`backend/app/api/v1/routes/autofix_history.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/api/v1/routes/autofix_history.py)
  - Fixed double prefix bug: changed router prefix from `/api/autofix/history` to `/autofix/history` (since `app/main.py` adds `prefix="/api"`), eliminating `404 Not Found` errors in the frontend Auto-Fix History panel.
- [`docs/backend/severe_fixes/token_autofix_studio_bridge_integration.md`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/knowledge/backend/severe_fixes/token_autofix_studio_bridge_integration.md)
  - Created comprehensive knowledge documentation with dates, challenges, and implementation details.
- [`docs/backend/cost-agent/token_vs_judge_fix_proposal_analysis.md`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/knowledge/backend/cost-agent/token_vs_judge_fix_proposal_analysis.md)
  - Authored in-depth architectural comparative analysis between the Token Efficiency Engine and the 8-Judge Evaluation Engine.
