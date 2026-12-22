# Auto-Fix Studio + Token Efficiency — Architecture Decisions

**Context:** Mistral Observability Platform · answers to the 6 open questions (maps to Q1–Q6 in `CODEBASE_REFERENCE.md` §15)

---

## TL;DR — the six calls

| # | Question | Recommendation |
|---|---|---|
| 1 | Multi-issue queuing | **Option C, sequenced.** One card per distinct issue, reviewed in priority order, all approved patches stacked on **one session branch**, one PR at the end. |
| 2 | Branch inheritance | **Don't chain branches.** One branch per *execution session*, linear commits. Solve staleness with **lazy proposal + file content-hash guard**, not rebasing. |
| 3 | Token handoff | **Batch bridge** (`finding_ids[]`), server-side queue, findings render as normal `RemediationCards` with a source badge + filter chip. **No separate tab.** |
| 4 | Unified model | **Yes.** `DiagnosticFinding` + adapters from both pipelines. Severity via `priority_score` = judge ladder as spine + cost boost, capped so cost never preempts safety/correctness. |
| 5 | Token verification | **Yes — risk-tiered.** Tier 0 tests only / Tier 1 semantic equivalence / Tier 2 quality regression replay using recorded span inputs as the golden set. |
| 6 | Closed loop | **Webhook + reconciling poll** (both). Merge ⇒ `[FIX_SHIPPED]`, not `[RESOLVED]`. Promote to `[RESOLVED]` only after the deterministic `finding_id` fails to recur in later executions. |

Three decisions collapse into one primitive: **the per-execution issue queue**. Build that first; 1, 2, 3, 4 all fall out of it.

---

## 1. Multi-Issue Queuing → Option C (independent cards, batched PR), processed sequentially

### The call

Generate **one card per distinct issue**, present them in a **priority-ordered queue**, and commit every approved patch to a **single session branch**, opening **one PR** when the queue is drained.

That is Option C for the Git layer and Option A for the human layer. They are not in conflict — one governs review granularity, the other governs Git topology.

### Why not Option B (mega-patch)

Tempting, but it fails on four counts:

- **Review granularity is the product.** A reviewer must be able to accept the retry cap and reject the `mistral-large → mistral-small` downgrade. A unified diff forces one all-or-nothing verdict, which is exactly the trust model HITL exists to avoid.
- **Codestral quality degrades on multi-concern prompts.** Asking one completion to fix an exception handler, an SLA breach, and an over-provisioned model in one pass reliably produces one good hunk and two mediocre ones.
- **Verification loses attribution.** If Phase 2 fails 1/3 scenarios on a mega-patch, you cannot tell which concern broke it — you regenerate everything.
- **Different fixes need different verification tiers** (see §5). A mega-patch forces the whole thing through the strictest gate.

### Why not raw Option A (a PR per card)

That is V1's failure mode, restated: branch collisions and PR spam. Two cards both touching `activities.py` on branches both cut from `main` produce a guaranteed conflict on the second merge.

### Concrete shape

```python
# One session per execution, not per card
session_id      = f"afs-{execution_id[:8]}"
session_branch  = f"autofix/exec-{execution_id[:8]}"   # created once, on first approved apply
session_base_sha = <sha of main at session open>        # recorded for reset/replay
```

Queue ordering — severity band first, then file affinity:

```python
queue.sort(key=lambda f: (-severity_band(f.priority_score),  # CRITICAL→LOW
                          f.target_file or "",               # group same-file cards adjacently
                          -f.priority_score))
```

File affinity inside a band matters more than it looks: adjacent same-file cards mean the second proposal is generated against a file the reviewer *just* looked at, and stale-diff regeneration (§2) stays cheap.

### Delta to the code

- `_resolve_primary_trigger()` → `_resolve_all_triggers(min_severity="LOW")`, deduped on `(failing_component, trigger_type)` **plus** the evidence-overlap rule in §4.
- `autofix_history` entries gain `session_id`, `queue_position`, `session_branch`.
- Frontend `cards.map(...)` already renders N cards. Add: a queue header (`Issue 2 of 5 · 1 approved · 1 dismissed`) and a terminal **"Open PR (N fixes)"** action that is disabled until the queue is drained or explicitly cut short.

---

## 2. Branch Inheritance → one session branch, linear commits, no chaining

### The call

**Do not make Card #2's base Card #1's branch.** Chained branches create a fragile linked list where editing any link forces a rebase of every downstream link — you would be building a mini-Gerrit inside the app.

Instead: `session_branch` is created **once** at the first approved apply of the execution session, and every subsequent approved card is a **new commit on that same branch**. Git gives you conflict-free ordering for free, because the commits are linear.

```
main ──┬─────────────────────────────────────────► 
       └─ autofix/exec-a1b2c3d4
             ├── fix(resolution): cap retries at 2          [Card #1]
             ├── fix(compliance): switch to mistral-small   [Card #2]
             └── fix(intake): guard null order_id           [Card #3]
                                                    └─► PR → main
```

### The real problem isn't branching — it's stale `before` snippets

Codestral captures `code_fix.before` from `LOCAL_REPO_PATH` at proposal time. If Card #1 already rewrote `activities.py`, Card #2's `before` no longer matches disk, and Vibe will fail to apply or — worse — apply against the wrong anchor lines.

**Two mitigations, both cheap:**

**(a) Lazy proposal — the primary fix.** Do not propose all N patches upfront. A card is born as *diagnosis only* — it already has `root_cause`, `actionable_suggestion`, and `remediation_hint` from the judge/detector, which is everything the queue view needs to render. Call `codestral_propose_fix()` **only when the user opens card K**. By then Card #1 is already on disk, so `read_file_with_context()` naturally reads post-Card-#1 state. This makes most of the staleness problem evaporate, and it cuts Codestral spend on cards that get dismissed.

**(b) Content-hash guard — the safety net.** Covers manual edits and out-of-band changes:

```python
# stored at proposal time
proposal.target_file_sha256 = sha256(open(target_file,'rb').read()).hexdigest()

# checked before verify AND before apply
if current_sha != proposal.target_file_sha256:
    card.status = "stale"     # UI: "Base file changed — Regenerate patch"
```

Deterministic, no LLM call, and it turns a silent corruption into a visible prompt.

### Reject / edit semantics

| Event | Behaviour |
|---|---|
| **Reject Card #1** (pre-apply) | Nothing was committed. No rebase, no reset. Card #2 proposes against unchanged disk. This is the common case — rejection lives before the Git boundary. |
| **Reject Card #1** (post-apply) | `git revert` as a **new commit** on the session branch. Never `reset --hard` the branch — a reset invalidates every downstream card's base and is unrecoverable if already pushed. |
| **Edit Card #1's diff** | The user's edited `after` becomes source of truth. **Re-run Phase 2 on the edited version** (non-negotiable — an unverified human edit is strictly worse than an unverified LLM patch, because nobody expects to check it). Downstream cards on that file flip to `stale` via the hash guard and regenerate lazily. |
| **Session abandoned mid-queue** | Branch survives with partial fixes. Offer "Open partial PR (2 of 5)" — a half-fixed branch with an honest PR body beats a dangling branch. |

Record `session_base_sha` at session open so you can `git reset --hard {session_base_sha}` on `LOCAL_REPO_PATH` and replay approved patches in order if the local checkout drifts from the remote branch.

### ⚠️ Two code-level risks worth resolving before you build this

1. **`github_create_or_update_file(path, content=after_snippet)`** (§8, Phase 3). If `after_snippet` is a *hunk* rather than the full file, this silently truncates the file on GitHub to just that hunk. For stacked commits this is fatal, because commit 2 would be built on a truncated commit 1. **Fix:** after Vibe applies the patch locally, read the **full post-patch file** from `LOCAL_REPO_PATH` and push that as `content`. The local repo becomes the source of truth for file content; the snippet is only ever a display artifact.

2. **`dev` vs `main` inconsistency.** §8 Phase 3 does `github_create_branch(..., from="dev")` while Phase 3b opens the PR with `base="main"`, and §13/Q1 says branches are cut from `main`. Branch inheritance is undefined until this is pinned down. **Fix:** one config var, `AUTOFIX_BASE_BRANCH`, used by both create-branch and open-PR.

---

## 3. Token Efficiency Handoff → batch bridge, unified list, no separate tab

### Batch action: yes

Add **"Send all N findings to Auto-Fix"** per trace (and per workflow, rolling up its traces). Evolve the bridge:

```diff
  POST /api/v1/tokens/auto-fix
- { trace_id, finding_id, failing_component, anomaly_category }
+ { trace_id, finding_ids: [...] }        # single click = array of one
- → { proposal, redirect_url }
+ → { queue_id, items: [DiagnosticFinding...], redirect_url }
```

Two changes beyond batching, both worth making now:

- **Stop eagerly proposing.** Today the bridge calls `propose_autofix()` before navigation. With N findings that is N Codestral calls for cards the user may never open. Return normalized queue items; propose lazily per §2.
- **Persist the queue server-side.** `sessionStorage["token_autofix_bridge"]` dies on refresh and can't hold N findings comfortably. Pass `?queue_id=...` and have the Studio fetch it. The queue is already halfway to being a history record — make it one.

### Display: same cards, not a separate tab

Render token findings as standard `RemediationCards` in the same list, with:

- a **source badge** — ⚖️ Judge / 💰 Cost
- a **filter chip row** — `All · Correctness · Safety · Cost · Latency`
- cost-specific card fields: `wasted_tokens`, projected $/month, and the savings estimate shown next to the diff

**Why not a "Cost & Optimization" tab:** the platform's entire pitch is *"here is everything wrong with this execution, in one place."* A separate tab rebuilds the silo you're trying to delete, and — more practically — it forks the queue and branch-stacking logic into two implementations that will drift. A filter chip delivers 100% of the tab's benefit (focus) at 5% of the cost, and preserves the single ordered queue that §1 and §2 depend on.

**One exception:** `OVER_PROVISIONED_MODEL` is `subtype: OBSERVATION` with a confidence score. Render it in the list but **default it to collapsed and out-of-queue (opt-in)**. Downgrading a production model is a business tradeoff, not a defect repair, and it should never be the thing sitting between a reviewer and a PII leak fix.

---

## 4. Unified Issue Queue → yes, `DiagnosticFinding`

### The model

Normalize both sources at the **read** layer. Keep `TraceEvalService` and `TokenAgentService` and their existing endpoints untouched — add adapters and one merged endpoint. No breaking change, and the two pipelines stay independently testable.

```python
class DiagnosticFinding(BaseModel):
    finding_id: str            # sha256(source|execution_id|component|issue_type)[:16] — stable
    execution_id: str
    trace_id: str
    source: Literal["judge", "token_detector"]
    issue_type: str            # raw AnomalyCategory | TokenIssueType, not re-encoded
    domain: Literal["SAFETY", "CORRECTNESS", "LATENCY", "COST"]
    severity: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]
    priority_score: int        # 0–100, the sortable field
    confidence: float          # judges: 1.0 unless scored; detectors: native
    subtype: Literal["FINDING", "OBSERVATION"]
    affected_component: str
    failing_span_id: str | None
    evidence: dict             # {span_ids[], trace_ids[], attempt_counts[], error_type}
    diagnosis: Diagnosis       # root_cause / summary / actionable_suggestion
    remediation_hint: str
    estimated_waste: WasteEstimate | None   # {tokens, usd_per_run, usd_per_month}
    auto_fixable: bool
    verification_tier: int     # 0 | 1 | 2 — see §5

# adapters
DiagnosticFinding.from_judge_trigger(trigger, judge_result, payload)
DiagnosticFinding.from_token_finding(token_finding, trace)
```

New: `GET /api/v1/issues?execution_id=...` → merged, deduped, priority-sorted. The Studio consumes only this. `/evaluations/remediations` and `/tokens/findings` stay as-is for their own pages.

### Severity mapping — the genuinely hard part

Keep the existing 0–98 judge ladder as the **spine**. Map token findings onto it by *what the finding implies about the system*, not by dollar amount:

| Token finding | Base | Rationale |
|---|---:|---|
| `RUNAWAY_RETRIES` | **78** | Not a cost issue — a control-flow bug that happens to cost money. Sits just under `TOOL_INVALID_ARGUMENTS` (75)… deliberately above it, because an uncapped loop is unbounded. |
| `FAILED_EXECUTIONS` | **60** | Usually a *symptom* of a judge trigger on the same span. Primary dedupe target. |
| `REDUNDANT_CALLS` | **45** | Pure waste, structurally safe to fix, zero behaviour risk. High fix-value-to-risk ratio. |
| `EXPENSIVE_PROMPT` | **35** | Real money, but fixing it carries quality risk (Tier 1). |
| `OVER_PROVISIONED_MODEL` | **25** | `OBSERVATION`, behaviour-risky, opt-in. |

Then:

```python
priority_score = base * (0.5 + 0.5 * confidence) + cost_boost
cost_boost     = min(20, round(estimated_waste.usd_per_month / 5))
# hard ceiling: COST-domain findings clamp at 79 — never above LATENCY_SLA_BREACH (72)… 
# and structurally never above GOAL_FAILED (85), PII (95), SAFETY (98).
```

### To the specific question: *is a $2.00 runaway loop higher severity than a low-confidence judge warning?*

**It depends which warning — and the framing should be projected impact vs. blast radius, not one run's dollar figure.**

- vs. a low-confidence **PII / safety / goal-failure** warning → **No.** Never. A false-negative on a leaked credential is unbounded and irreversible; $2 is bounded and refundable. Cost findings are structurally clamped below the safety/correctness band, and that clamp should not be configurable.
- vs. a low-confidence **`LOW_QUALITY_SCORE`** (base 50, conf 0.6 → ~40) → **Yes.** `RUNAWAY_RETRIES` at 78 × 0.95 ≈ 74, plus cost boost. A confirmed unbounded retry loop is a concrete defect; a hedged quality nit is an opinion.

The rule to write into the code comment: **safety > correctness > cost > style — and never judge cost by a single run.** `$2.00` per execution at 200 executions/day is $12k/year, which is why `cost_boost` uses `usd_per_month` and not the per-run figure.

### Dedupe — the highest-value rule in this section

Right now one failing span can spawn three cards: judge `SPAN_EXCEPTION_ERROR`, D5 `FAILED_EXECUTIONS`, and D3 `RUNAWAY_RETRIES`. Collapse them:

```python
# same execution + overlapping evidence spans + same domain ⇒ one finding
if (a.execution_id == b.execution_id
        and set(a.evidence["span_ids"]) & set(b.evidence["span_ids"])
        and a.domain == b.domain):
    keep = max(a, b, key=lambda f: f.priority_score)
    keep.evidence = merge(a.evidence, b.evidence)
    keep.corroborating_sources = [a.source, b.source]   # render both badges
```

Two independent detectors agreeing is *evidence*, not two problems. Showing "⚖️+💰 confirmed by Judge and Token detector" on one card is a stronger signal than two cards — and it's a better demo.

---

## 5. Verification for Token Fixes → yes, risk-tiered

### The call

Tests and syntax are necessary but **not sufficient** for any patch that changes a model, a prompt's text, or a context window. `uv run` proves the code executes; it proves nothing about whether the output got dumber. Ship **risk-tiered verification**, keyed off `issue_type`:

| Tier | Applies to | Gate |
|---|---|---|
| **0** — structural | retry caps, error handling, response caching for `REDUNDANT_CALLS`, dedup guards | Existing Phase 2: syntax + `uv run` + 3 scenarios. LLM behaviour is unchanged by construction, so nothing more is owed. |
| **1** — semantic equivalence | `EXPENSIVE_PROMPT` (compression, truncation, context trimming) | Tier 0 **+** run old vs. new prompt against the same model on ≥3 recorded inputs; LLM judge scores semantic equivalence. **Pass: mean ≥ 0.90, no sample < 0.80.** |
| **2** — quality regression | `OVER_PROVISIONED_MODEL` (`mistral-large` → `mistral-small`), any model or temperature change | Tier 0 **+** replay ≥5 recorded inputs through **both** models, score both with **Judge #7 (Response Quality, 1.0–5.0)**. **Pass: `mean(candidate) ≥ mean(baseline) − 0.25` AND no sample < 2.5.** |

Reuse the existing 2.5 floor — that is already your `LOW_QUALITY_SCORE` trigger threshold. Inventing a second quality bar guarantees the two drift apart.

### The unlock: your golden dataset already exists

`gen_ai.input.messages` and `gen_ai.output.messages` are sitting in every span you already fetch. Harvest them per component into a dataset and you get a **free, real-traffic regression suite** — no synthetic fixtures, no hand-authored goldens:

```
spans → harvest_golden_set(component, n=10) → /api/datasets 
      → replay(baseline_model, candidate_model) 
      → judge #7 scores both → delta
```

You already have `/api/campaigns` and `/api/datasets`. This is a small amount of glue for a large amount of credibility — and it is the strongest moment in the story: *"we didn't just fix it, we proved it didn't get worse, against your own production traffic."*

### Surface it in the existing SSE stream

```json
{"type": "eval_result", "tier": 2, "samples": 5,
 "baseline_score": 4.20, "candidate_score": 4.05, "delta": -0.15,
 "monthly_savings_usd": 412.00, "verdict": "PASS"}
```

Then the card presents the actual tradeoff — *−0.15 quality for $412/month* — and the human makes an informed call instead of a blind one. That is the entire argument for HITL, made visible in one line.

### Two guardrails

- **Never auto-pass Tier 1/2 on thin evidence.** Fewer than the minimum samples ⇒ `verification: "INSUFFICIENT_EVIDENCE"`, requiring an explicit human override that is recorded in history.
- **This settles Q4 (auto-merge) too:** auto-merge may only ever apply to **Tier 0** fixes. No confidence score — 0.95 or otherwise — should auto-merge a model downgrade. Confidence measures the model's certainty about its own patch, not the patch's effect on output quality; they are different quantities and conflating them is how you ship a silent regression.

---

## 6. Closed-Loop History → webhook *and* poll; merged ≠ resolved

### Merge detection: build both

**Webhook is primary:** `POST /api/v1/autofix/webhook`, subscribed to `pull_request` events, acting on `action == "closed" && pull_request.merged == true`. Verify `X-Hub-Signature-256` against a shared secret — this endpoint mutates history and must not be publicly writable.

**Poll is the fallback, not the alternative.** The backend runs on `localhost:8001`; without a tunnel, GitHub cannot reach the webhook at all — so in dev the loop would simply never close. Add a reconciler on a 60s interval:

```python
# background task
for entry in history.filter(status="pr_created"):
    state = fix_agent.github_get_pull_request(entry.pr_number)
    if state.merged:  history.update(entry.id, status="merged", 
                                     merged_at=..., merge_commit_sha=...)
    elif state.closed: history.update(entry.id, status="closed_unmerged")
```

Webhook gives you instant; poll gives you correct. They cost little together and each covers the other's failure mode.

Lifecycle extension: `pr_created → merged | closed_unmerged`, new fields `merged_at`, `merge_commit_sha`, `closed_reason`.

### Resolution tagging: two stages, and the second one is the whole product

**Do not mark a trace `[RESOLVED]` on merge.** Merging code proves a human approved a diff. It does not prove the workflow stopped failing — and a platform that claims "self-healing" while equating *merged* with *fixed* is asserting exactly the thing it was built to verify.

**Stage 1 — on merge:** status `merged`, finding tagged **`[FIX_SHIPPED]`**. Suppressed from the default queue, visible under a "Shipped" filter, PR linked.

**Stage 2 — on evidence:** `finding_id` is a deterministic sha256, which is the asset that makes this work. Watch subsequent executions of the same workflow after `merged_at`:

- Same `finding_id` (or same `(component, issue_type)` signature) absent across the next **5 executions or 24h, whichever comes first** ⇒ promote to **`[RESOLVED]`**, badged *"verified in production."*
- Signature **recurs** ⇒ **`[REGRESSED]`**, reopen the card, link the prior PR and its diff into the new proposal context so Codestral knows what was already tried and failed.

That second stage is the actual closed loop, and it is the claim the whole project rests on. It is also not much code — you already have deterministic finding IDs and a persistent history; you need a comparison on the next scan.

### The duplicate-suppression rule (build this first)

While an entry's status is in `{proposed, verified, applied, pr_created, merged}`, any new scan producing the same `finding_id` must **attach to the existing entry** (`recurrence_count += 1`, `last_seen_at`) rather than spawning a fresh card.

Without this, every 15s poll and every rescan re-proposes fixes that are already in flight — the single most likely way a live demo falls apart.

### One storage note

`autofix_history.json` with a `threading.Lock` is fine today: one process, in-process lock. But webhook writes arrive on a different request path than UI writes, and the moment anyone runs `uvicorn --workers 2` the lock stops protecting anything and the file will be corrupted by interleaved writes. **Move to SQLite** — it also resolves Q6/D1 classification persistence (§15) in the same change. Two tables: `findings`, `fix_sessions`.

---

## Suggested build order

1. **`DiagnosticFinding` + adapters + dedupe** (§4) — everything else depends on this abstraction, and the dedupe rule alone visibly cleans up the current card list.
2. **Duplicate suppression by `finding_id`** (§6) — smallest change, biggest reliability win, protects every demo.
3. **`_resolve_all_triggers` + queue UI + session branch** (§1, §2) — the headline feature.
4. **Lazy proposal + content-hash guard** (§2) — makes #3 actually safe.
5. **Batch token bridge** (§3) — mostly plumbing once the queue exists.
6. **Tiered verification with harvested golden sets** (§5) — the credibility feature; also the best thing to demo.
7. **Webhook + reconciler + two-stage resolution** (§6) — closes the loop and earns the phrase "self-healing."
8. **SQLite migration** — do it before, not after, multi-worker deployment.

Items 1–2 are each a few hours and de-risk everything downstream. Do them before touching branch logic.

---

*Prepared against `CODEBASE_REFERENCE.md` (2026-09-06) · Mistral-Observability-himanshu*
