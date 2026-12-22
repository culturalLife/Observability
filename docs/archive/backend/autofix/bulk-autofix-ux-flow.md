# Correcting the UI/UX Flow: Token Efficiency → Auto-Fix (Multi-Fix)

## 0. TL;DR Recommendation

**Do not pick Option A *or* Option B. They are different phases of the same flow, not competing designs.**

- **Triage happens in place** on `/tokens` (Option A's panel) — cheap, no LLM synthesis, instant.
- **Execution happens in the Studio** on `/evaluations` (Option B's multi-card) — expensive, stateful, needs the GitOps lifecycle UI.
- **The handoff carries a `batch_id`, not a payload.** Kill the `sessionStorage` array idea.

The single-fix bridge stays exactly as-is. Bulk is a *superset* route, not a mutation of the existing one.

---

## 1. Why the Current Flow Breaks Under Multi-Fix

Four assumptions in the single-fix bridge silently fail when N > 1:

| # | Assumption | What breaks at N > 1 |
|---|---|---|
| 1 | **Payload fits in `sessionStorage`** | `sessionStorage` caps at ~5 MB per origin. One Codestral proposal carries `root_cause`, `code_fix.before/after`, `callable_metadata`, and 3 Pydantic `synthetic_test_inputs`. That's realistically 8–40 KB. Five to eight of those is survivable; a 12-issue trace with large `before/after` blocks is not. And it silently throws `QuotaExceededError` mid-write, leaving a half-written bridge. |
| 2 | **Synthesis is fast enough to hide behind a navigation** | One `propose_autofix()` call is a multi-turn Codestral agent loop with `search_local_codebase` / `read_codebase_file` tool calls. That's 8–30s. Running N of them *before* navigating means the user stares at a frozen "Propose Auto-Fix Patch" button on `/tokens` for 2–4 minutes with zero feedback and no way to cancel. This is the single worst part of the current envisioned flow. |
| 3 | **The bridge is read once, on mount** | `evaluations.tsx` reads `sessionStorage` in a `useEffect` and seeds `card_0`. A page refresh, a back-nav, or opening the Studio in a second tab either replays a stale batch or loses it entirely. With one card that's an annoyance; with a 6-card batch where 3 are already verified and 1 has an open PR, it's data loss. |
| 4 | **One fix = one branch = one PR** | `fix_agent_service.py` creates `fix/autofix-<trace_id>-<timestamp>` per apply. Six fixes on one trace produce six branches off `main`. If two findings touch the same file — very likely, since D2 (redundant calls), D4 (heavy prompts), and D6 (context growth) all commonly land on the same activity module — you get **guaranteed merge conflicts between your own PRs**. Your ARCHITECTURE.md already flags this ("fractured PRs") but the envisioned UI doesn't solve it. |

There's also a fifth, subtler one: on mount, `evaluations.tsx` **auto-triggers batch evaluation** for the trace at the same time it hydrates cards. With one card that's a race you get away with. With N cards it's N judge dispatches racing N hydrations, and the UI flickers between "loading judges" and "proposal ready" states unpredictably.

---

## 2. The Corrected Flow

```
┌─ /tokens ──────────────────────────────────────────────────────────┐
│                                                                    │
│  PHASE 0 — TRIAGE (in-place, no navigation, no LLM synthesis)      │
│  ─────────────────────────────────────────────────────────────     │
│  User clicks "Diagnose All Issues" on a trace                      │
│    → GET /api/tokens/traces/{id}/bulk-diagnosis   (already built)  │
│    → Token Inspector drawer swaps findings list for REMEDIATION    │
│      PLAN: checkbox per issue, grouped by target file/agent,       │
│      each row showing detector, component, wasted tokens, $        │
│    → Running total updates as boxes toggle:                        │
│      "4 of 7 selected · ~18,400 tokens/run · ~$0.21/run"           │
│    → Conflict badges appear inline (see §4)                        │
│    → Primary CTA: [ Synthesize 4 Patches → ]                       │
└────────────────────────┬───────────────────────────────────────────┘
                         │ POST /api/tokens/traces/{id}/auto-fix/batch
                         │ body: { finding_ids: ["F1","F3","F4","F7"] }
                         │ returns IMMEDIATELY: { batch_id, status:"synthesizing" }
                         ▼
┌─ /evaluations?batch_id=btc_... ────────────────────────────────────┐
│                                                                    │
│  PHASE 1 — SYNTHESIS (streaming, user is already here)             │
│  ─────────────────────────────────────────────────────────────     │
│  Navigate INSTANTLY. Do not wait for synthesis.                    │
│  Studio renders 4 skeleton cards, each "Synthesizing…" with the    │
│  detector name + target component already known from triage.       │
│  Cards fill in one-by-one as the backend completes each proposal   │
│  (SSE stream, or poll GET /api/gitops/batch/{batch_id} @ 2s).      │
│                                                                    │
│  PHASE 2 — VERIFY (per-card + batch)                               │
│  PHASE 3 — APPLY (grouped, one PR)                                 │
└────────────────────────────────────────────────────────────────────┘
```

### The single most important change

**Navigate first, synthesize second.** Right now the mental model is "do the work, then show the result." Invert it: the Studio *is* the progress UI. The user gets a populated, purposeful screen in ~200ms instead of a dead button for three minutes. Every skeleton card already has real content from the triage step (detector, component, estimated savings), so it never looks empty.

---

## 3. Replace the sessionStorage Bridge with a Server-Side Batch

This is the structural fix that makes everything else possible.

**New backend object** — persist alongside `autofix_history.json` (same service, `autofix_history_service.py`):

```jsonc
{
  "batch_id": "btc_a7f3",
  "trace_id": "tr_...",
  "source": "token_efficiency",
  "created_at": "...",
  "status": "synthesizing | ready | partial | applied",
  "items": [
    {
      "item_id": "card_0",
      "finding_id": "F1",
      "detector": "D8_CACHE_COLLAPSE",
      "failing_component": "fetch_claims",
      "target_path": "workflows/claims/activities.py",   // for conflict grouping
      "track": "B",                                       // A = cloud agent, B = local code
      "status": "pending | synthesizing | ready | verified | failed | applied | skipped",
      "proposal": { /* Codestral or RemediationAgent payload */ },
      "verification": { /* vibe results */ },
      "error": null
    }
  ],
  "pr": { "branch": "fix/autofix-tr_...-batch", "url": null, "item_ids": [] }
}
```

**Endpoints:**

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/tokens/traces/{trace_id}/auto-fix/batch` | Create batch from selected `finding_ids`. Returns `{batch_id}` immediately; synthesis runs as a background task. |
| `GET` | `/api/gitops/batch/{batch_id}` | Full batch state. Poll target, or SSE. |
| `POST` | `/api/gitops/batch/{batch_id}/verify` | Batch sandbox verification (§5). |
| `POST` | `/api/gitops/batch/{batch_id}/apply` | Grouped apply + unified PR (§4). |
| `POST` | `/api/gitops/batch/{batch_id}/items/{item_id}/retry` | Re-synthesize one failed item. |

**Why this beats `sessionStorage`:**
- Refresh-safe, back-button-safe, shareable-URL-safe, second-tab-safe.
- No size ceiling.
- The batch is auditable — it lands in `/api/autofix/history` for free, which you already surface.
- Synthesis failure on item 3 of 6 no longer kills the whole handoff.

**Migration:** keep `token_autofix_bridge` for the existing single-fix path so nothing regresses. Internally, make single-fix a batch of one over time — but don't block the bulk work on that refactor.

---

## 4. Conflict Grouping & the Unified PR

This is the part that has real engineering consequence, not just pixels.

**Group batch items by `target_path` (Track B) or `target_agent_id` (Track A).**

In the triage panel (Phase 0), render selections grouped by target, not flat by detector:

```
▸ workflows/claims/activities.py                    3 fixes · ~11,200 tok
    ☑ D8  Cache Collapse         fetch_claims       ~6,100 tok
    ☑ D2  Redundant Calls        fetch_claims       ~3,900 tok   ⚠ same function
    ☑ D4  Token-Heavy Prompt     build_context      ~1,200 tok
▸ ag_9k2m  ClaimsTriageAgent                        1 fix   · ~7,200 tok
    ☑ D1  Over-Provisioned Tier  (large → small)    ~7,200 tok
```

The `⚠ same function` badge is the important affordance: **two patches on the same callable cannot be synthesized independently.** When two selected findings share a `target_path` *and* a callable, send them to Codestral as a **single combined proposal request** — one `code_fix` addressing both root causes — rather than two proposals that will each rewrite the other's `before` block into staleness.

Concretely, in `gitops_service`, add a pre-synthesis coalescing step:

```
group items by (target_path, callable_name)
  if group size == 1 → propose_fix(item)              # existing path
  if group size  > 1 → propose_combined_fix(items)    # one agent call, N root causes,
                                                      # one before/after, merged tests
```

This drops your agent call count *and* eliminates the conflict class entirely. It's a backend change but it's driven by a UI decision, which is why it belongs in this doc.

**PR strategy:** one branch, `fix/autofix-<trace_id>-batch-<ts>`, with one commit per target file, and a PR body assembled from each item's `pr_summary` under a shared header carrying the `bulk-diagnosis` `workflow_objective` and the summed `estimated_token_savings`. Track A (cloud agent) items apply directly via `client.beta.agents.update()` and are listed in the PR body as an **"Applied out-of-band"** section, since they never touch Git — this keeps the audit trail in one place even though the execution paths differ.

---

## 5. Studio UI: What Actually Changes on `/evaluations`

**Add a Batch Rail** — a sticky header above the cards, present only when `batch_id` is in the search params:

```
┌──────────────────────────────────────────────────────────────────────┐
│ Batch btc_a7f3 · trace tr_8f2c · from Token Efficiency               │
│ ●●●○○  3 of 5 synthesized                                            │
│ ✓ 2 verified   ⚠ 1 failed   ○ 2 pending                              │
│ Est. savings 18,400 tok/run (~$0.21)                                 │
│           [ Verify All ]  [ Apply Verified & Open PR (2) ]           │
└──────────────────────────────────────────────────────────────────────┘
```

Rules that make this feel right rather than chaotic:

1. **Cards render immediately as skeletons, in the triage order the user chose.** Never reorder mid-flight — position stability is what makes a streaming list feel calm instead of jumpy.
2. **Each card is independently actionable.** Verify, dismiss, retry, and edit stay per-card. Batch actions are strictly a convenience layer over per-card state — never a separate state machine. If you build two state machines you will spend the rest of the project reconciling them.
3. **`Apply All` is disabled until every included item is `verified`.** Its label carries the count so intent is unambiguous: `Apply Verified & Open PR (2)`, not `Apply All`.
4. **Dismissing a card sets `status: "skipped"`, doesn't delete it.** The audit history should record what was proposed and declined, not just what shipped.
5. **Suppress the auto-triggered batch judge evaluation when `batch_id` is present.** The user arrived with a specific remediation intent; don't spend judge calls and screen space on a parallel evaluation run they didn't ask for. Offer it as a secondary action instead: `[ Also run judges on this trace ]`.
6. **Partial failure is a first-class state.** If item 3 fails synthesis, that card shows the error and a `Retry` button; the other four proceed normally. Batch status becomes `partial`, and `Apply` remains available for the healthy subset.

---

## 6. Two Ambiguities Worth Resolving Before You Build

**A. Should Track A (cloud agent) and Track B (local code) fixes coexist in one batch?**
My recommendation: yes, but visually segregated in the Studio — a divider with `Applied directly to Mistral platform · no PR` on the Track A group. They have genuinely different irreversibility profiles: a Track B fix sits in a PR awaiting human review, while `client.beta.agents.update()` is **live the moment it fires**. Mixing them under one undifferentiated `Apply All` button is how someone accidentally mutates a production agent while thinking they opened a draft PR. If you'd rather be conservative, require a separate explicit confirm for the Track A group.

**B. What does `bulk-diagnosis` return today versus what triage needs?**
Your endpoint returns `workflow_objective`, `issues_detected`, `recommended_remediation_plan`, and `estimated_token_savings`. For the triage checkboxes to work, each entry in `issues_detected` must carry a **stable `finding_id`, a `target_path`/`target_agent_id`, and a per-issue `estimated_savings`**. If `estimated_savings` currently only exists as a trace-level total, the running-total counter in the panel can't be built. That's the one thing I'd verify in `token_agent_service.py` before starting the frontend work.

---

## 7. Build Order

1. Add per-issue `finding_id`, `target_path`, `estimated_savings` to `bulk-diagnosis` output. *(unblocks everything)*
2. Batch object + `POST .../auto-fix/batch` + `GET /api/gitops/batch/{id}`, synthesis as a background task.
3. Triage panel in the Token Inspector drawer — checkboxes, grouping, running total. Ships value on its own even before the Studio changes land.
4. Batch Rail + skeleton cards + polling hydration in `evaluations.tsx`.
5. Same-callable coalescing (`propose_combined_fix`).
6. Grouped apply + unified PR.

Steps 1–4 give a complete, coherent flow. Steps 5–6 are what make it safe to actually merge the output.
