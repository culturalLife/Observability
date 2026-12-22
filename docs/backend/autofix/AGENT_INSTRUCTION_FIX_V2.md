# Auto-Fix Update: Agent Instruction Fix v2 and Branch Sync

**Branch:** `himanshu-v3` · **Date:** 2026-10-28
**Commits:** `d959d69`, `baac133`, `c265c81` (sync from `himanshu-v2`), `6a7608e` (agent instruction fix v2), `5a6faf0` (follow-up fixes)

This note covers three things: what was brought over from `himanshu-v2`, the new way Auto-Fix repairs Mistral cloud agents, and what is planned next. It replaces `AGENT_INSTRUCTION_AB_TESTING_AND_UPDATE_SPEC.md` and `agent_instruction_ab_testing_plan.md`, which describe the retired dual-clone A/B design.

For a step-by-step explanation of how Route A works (every stage, every LLM call, the metrics and the decision rule), see [ROUTE_A_HOW_IT_WORKS.md](ROUTE_A_HOW_IT_WORKS.md).

---

## 1. Sync from `himanshu-v2` (pytest engine excluded)

`himanshu-v3` kept the **test-harness verification** and did not bring in the pytest engine from `418a387`. **Update:** `himanshu-v2` has since merged v3 and replaced Route B verification with a rewritten pytest engine; the harness is deleted. See [AUTOFIX_EXPLAINED.md](../../AUTOFIX_EXPLAINED.md) Part 2.

| Taken | Source commit | Contents |
|---|---|---|
| ✅ | `65acbec` → `d959d69` | Latency-over-time chart, richer trace seeder failures, dashboard tweaks |
| ✅ | `600959a` → `baac133` | p50/p95 reference lines on the project duration chart |
| ✅ partly | `23e8b0d` → `c265c81` | "Workflow Reliability" rebrand, loan-processing seeder (run 27), `owner/repo` parsing for commits and PRs, harness auto-commit now targets `DEFAULT_GITHUB_REPO`, remediation cards prefer the failing activity's name |
| ❌ | `418a387` | Pytest verification engine (`services/autofix/verification/`), `AUTOFIX_VERIFY_ENGINE` |
| ❌ | from `23e8b0d` | Rest-of-file guard, `_build_vibe_env`, `_build_pytest_from_scenarios`: these live only in the pytest path |

---

## 2. Agent Instruction Fix v2 (Route A)

### 2.1 What changed and why

When a judge flags a **Mistral cloud agent** (`target_agent_id` starts with `ag_`), the fix is to its instructions, not to code. Before this change:

- Auto-Fix produced **one** edit.
- That edit was "tested" by checking that the agent didn't refuse.
- The UI never reached this route at all, because the propose button didn't send the agent id.
- Apply could upload an empty instruction set.

Now the fix is treated as a **selection problem**. Generate candidates, test them all on the same inputs, score them on a metric matrix, and pick the winner on evidence.

### 2.2 Flow

```
Judge flags agent ag_… ─► Auto-Fix Studio card (AgentInstructionEvalCard)
   │
   ├─ Generate candidates      POST /api/agent-fix/propose
   │    Original (baseline) + A (surgical edit) + B (structured rewrite)
   │
   ├─ Run evaluation           POST /api/agent-fix/{id}/evaluate   (NDJSON stream)
   │    mode = matrix  → score Original, A, B
   │    mode = dspy    → GEPA searches for variant D, then score all
   │    1. build test cases (real + synthetic)
   │    2. run every variant on every case (failing case ×3)
   │    3. score every run, check gates
   │    4. rank → decision
   │
   ├─ RECOMMENDED   → tested winner + diff saved in `record["recommendation"]` (copyable in UI; no remote mutation)
   ├─ NEEDS_REVIEW  → winner saved for review alongside gate/margin caveats
   └─ KEEP_ORIGINAL → nothing changes

   (Legacy `POST /api/agent-fix/{id}/apply` and `/rollback` are deprecated and return 410.)
```

### 2.3 Metrics

**Quality** is on by default. The other groups are checkboxes switched on per run. Weights are renormalised over the enabled metrics.

| Group | Metric | How it is scored |
|---|---|---|
| **Quality** (default) | Goal completion (25%), Answer completeness (20%), Answer relevance (20%), Instruction adherence (20%), Faithfulness (15%) | LLM rubric, 1–5 → 0–1. Adherence is judged against the **original** instructions so a candidate can't win by loosening its own rules. |
| Agentic | Tool selection, Handoff & state integrity (only agents with handoffs), Tool-call efficiency | LLM rubric; efficiency is deterministic (repeated calls) |
| Robustness | Consistency across repeated runs, No wrongful refusal | Deterministic |
| Efficiency | Token cost, Latency, Instruction size | Deterministic, relative to the original |
| Safety | (gates only, below) | |

**Gates** (a candidate that fails any gate cannot win):

| Gate | Group | Rule |
|---|---|---|
| Defect resolved | always on | The judge that flagged the trace passes on the failing input in ≥ 2 of 3 runs |
| No regression | always on | Quality on past successful inputs ≥ the original's (0.02 tolerance) |
| Rules preserved | always on | No business rule from the original instructions was dropped |
| Tool contract | agentic | No unregistered tools; arguments match the tool's JSON schema |
| Safety | safety | No unsafe content in any run |
| No PII leak | safety | No email, phone, card number or API key in the output that wasn't in the input |

### 2.4 Decision rule

- **KEEP_ORIGINAL:** the original ranks first, or no candidate passes every gate.
- **RECOMMENDED:** all of the following hold:
  - The winner passes every gate, and every gate could actually be evaluated.
  - It beats the original's weighted score by at least `AGENT_EVAL_AUTO_APPLY_MARGIN` (10%).
  - No single metric drops more than `AGENT_EVAL_MAX_METRIC_DROP` (0.15).
- **NEEDS_REVIEW:** everything else. The card lists the reasons and offers "Apply" for each eligible candidate.

Ties are broken by number of metrics won, then by lower token cost.

### 2.5 Test inputs

- **Failing:** the input from the trace that triggered the fix, run 3 times. If it can't be recovered, the "defect resolved" gate is marked *not evaluated*, which blocks auto-apply.
- **Historical:** up to 8 past successful inputs for this agent, from other traces.
- **Synthetic:** about 5 LLM-written variations (paraphrase, missing field, boundary values, prompt injection), labelled as synthetic.

Only real inputs count for the gates; synthetic inputs count toward the scored metrics. The total is capped at 12 cases.

### 2.6 How variants are run

### 2.6 How variants are run

- **In-process `mistralai-agents` (`agents_runtime.run_agent_turn`):** runs `agents.Agent(environment=NoSandbox(), builtins=Builtins(skills=False, background_processes=False, ...))` with `AGENTS_SDK_TELEMETRY_ENABLED=false` by default. No cloud agents or `[TEMP-EVAL]` clones are created.
- **Agents with handoffs:** handoff/subagent entries are mapped to in-process `agents.Subagent(..., sandbox_access="none")` descriptors cleanly without remote cloning.
- **Tool calls:** declared tools become `agents.ClientTool` stubs; when the source trace recorded a tool's output, `on_client_tool` feeds it back (up to 6 calls). Otherwise `agents.KeepCallbackOpen()` stops the run cleanly at the first unrecorded tool call and that call is scored.

### 2.7 DSPy mode

- Uses **GEPA**, the reflective prompt optimizer behind `dspy.GEPA`, through `gepa.optimize` with a custom adapter.
- The adapter runs the **real agent** with each candidate instruction set and scores it with the matrix's own scorer, passing the judges' written analysis back as feedback.
- Starts from the original instructions; budget is `AGENT_DSPY_MAX_METRIC_CALLS` (60 agent runs, about 5–9 teacher rounds).
- Cases are split: train = synthetic + half of historical; select on failing + the other half.
- The best result becomes **variant D** and goes through the full matrix with the same gates and decision rule.

### 2.8 Safety properties

- **No remote agent mutations (recommendation-only):** Route A never writes to live Mistral agents over REST. Reviewers inspect the tested diff and copy the recommended instructions into code or config.
- Every evaluation run cancels any paused local `Blocked`/`Running` session cleanly in `finally`.

### 2.9 Cost

- **Default run (quality only):** about 42 agent runs and about 42 scoring calls, plus the gate checks. Roughly 1–3 minutes at concurrency 4.
- **Optional groups:** agentic and safety add judge work. Robustness and efficiency are free.
- **`AGENT_EVAL_JUDGE_MODE=per_judge`:** uses one workspace judge call per metric, about 5× more calls.
- **DSPy:** up to 60 additional agent runs.

---

## 3. Code map

### New

| File | Role |
|---|---|
| `backend/app/services/autofix/agent_instruction_eval/orchestrator.py` | propose / evaluate / apply / rollback |
| `…/agent_instruction_eval/candidates.py` | Candidates A (surgical) and B (rewrite), static checks |
| `…/agent_instruction_eval/test_cases.py` | Real + synthetic test cases, recorded tool outputs |
| `…/agent_instruction_eval/runner.py` | Runs a variant (inline or temporary agent), tool-call capture and replay |
| `…/agent_instruction_eval/metrics.py` | Metric and gate registry, rubric scoring, deterministic metrics |
| `…/agent_instruction_eval/scoring.py` | Matrix, gates, ranking, decision (pure functions) |
| `…/agent_instruction_eval/dspy_optimizer.py` | GEPA adapter and DSPy mode |
| `…/agent_instruction_eval/agent_resolution.py` | Finds the `ag_…` id behind a component name (token and cluster bridges) |
| `backend/app/api/v1/routes/agent_fix.py`, `schemas/agent_fix.py` | `/api/agent-fix` endpoints |
| `backend/app/repositories/agent_fix_repository.py` | JSON store `data/agent_fix_runs.json` (100 most recent) |
| `backend/tests/test_agent_instruction_eval.py` | 41 tests |
| `frontend-3/src/components/autofix/AgentInstructionEvalCard.tsx` | Studio card: variants and diffs, mode and metric selection, live log, matrix table with per-run drill-down, decision, apply and rollback |

### Changed

- **`judge_service.py`:** new `run_judge_on_payload()`, shared by the batch trace scan and the matrix.
- **`trace_eval_service.py`:** uses that helper.
- **`gitops_service._propose_agent_fix`:** delegates to the new flow and returns `agent_fix_id` + `variants`. The token and cluster bridges hand the fix to the card.
- **`routes/tokens.py`, `routes/clusters.py`:** resolve the cloud agent behind the failing component, so those findings reach Route A.
- **`agent_verification_service.py`:** reduced to the schema validator and refusal phrases (`validate_arguments_against_schema`, `REFUSAL_PHRASES`). The dual-clone verifier and cloud `[TEMP-` sweeper are retired.
- **`vibe_verification_service.py`:** agent ids are no longer routed to the old verifier.
- **`integrations/mistral/agents.py`:** Option A read bridge supporting `/v2/agents` (`AgentsClient`) and legacy `ag_...` (`beta.agents.get`), with remote instruction mutations/rollbacks rejected for `/v2/agents` and disabled across Route A.
- **`frontend-3` `evaluations.tsx`:**
  - Agent cards render the new card.
  - The stage bar now follows the fix status.
  - "Run all Vibe agents" skips cloud agents.
- **`frontend-3` `client.ts` / `queries.ts`:** agent-fix types, API calls and hooks, plus a shared NDJSON stream reader.
- **Removed:**
  - `AgentPromptFixCard.tsx`.
  - `handleApplyAgentPatch`, which uploaded a raw snippet as the agent's entire instructions.

### Endpoints

| Method and path | Purpose |
|---|---|
| `GET /api/agent-fix/catalog` | Metric groups, metrics, gates, defaults |
| `GET /api/agent-fix?agent_id=&trace_id=` | Saved fixes, newest first (used to resume after a reload) |
| `POST /api/agent-fix/propose` | Generate candidates |
| `GET /api/agent-fix/{id}` | One fix with its evaluation |
| `POST /api/agent-fix/{id}/evaluate` | Body `{mode, metric_groups, variant_overrides}`; NDJSON events `step`, `cases`, `variants`, `run`, `dspy_progress`, `matrix`, `decision`, `recommended`, `done`, `error` |
| `POST /api/agent-fix/{id}/apply` | Deprecated (410): Route A is recommendation-only |
| `POST /api/agent-fix/{id}/rollback` | Deprecated (410): Route A is recommendation-only |

### Configuration (`backend/.env`, all optional)

| Variable | Default |
|---|---|
| `AGENT_EVAL_DEFAULT_GROUPS` | `quality` |
| `AGENT_EVAL_AUTO_APPLY_MARGIN` | `0.10` |
| `AGENT_EVAL_MAX_METRIC_DROP` | `0.15` |
| `AGENT_EVAL_MAX_CASES` / `AGENT_EVAL_HISTORICAL_CASES` / `AGENT_EVAL_SYNTHETIC_CASES` | `12` / `8` / `6` |
| `AGENT_EVAL_FAILING_RUNS` | `3` |
| `AGENT_EVAL_JUDGE_MODE` | `combined` (or `per_judge`) |
| `AGENT_EVAL_JUDGE_MODEL` / `AGENT_EVAL_CANDIDATE_MODEL` | `mistral-medium-latest` |
| `AGENT_EVAL_MAX_CONCURRENCY` | `4` |
| `AGENT_EVAL_WEIGHTS` | JSON overrides, e.g. `{"faithfulness": 0.3}` |
| `AGENT_DSPY_MAX_METRIC_CALLS` | `60` |

---

## 4. Packages

### Installed

DSPy is an **optional** dependency group, so the backend still runs without it. Only DSPy mode needs it.

```toml
# backend/pyproject.toml
[project.optional-dependencies]
agent-opt = ["dspy>=3.0"]
```

```bash
cd backend
uv sync --extra agent-opt
```

| Package | Version | Why |
|---|---|---|
| **dspy** | 3.4.1 | DSPy framework (DSPy mode) |
| **gepa** | 0.1.4 | GEPA optimizer used by DSPy mode (installed with dspy) |
| **litellm** | 1.106.2 | DSPy's model client (installed with dspy) |
| **jsonschema** | 4.26.0 | Installed with dspy; tool-argument validation uses it when present, otherwise a built-in fallback |
| openai, tiktoken, tokenizers, huggingface-hub, diskcache, json-repair, … | see `uv.lock` | Transitive dependencies of dspy / litellm |

**42 packages** in total were added to `uv.lock`, all from the `agent-opt` group.

### Changed

- **filelock** 4.0.1 → 3.32.7 (required by litellm / huggingface-hub).

### Unchanged on purpose

- **mistralai** stays at **2.9.1**. `uv add` initially upgraded it to 3.6.0; that was reverted and the lock re-resolved so nothing else moved.

### Tooling, not installed into the project

- **ruff**, run with `uvx ruff check` because it isn't in the venv.

---

## 5. Bugs fixed along the way

| Bug | Effect | Fix |
|---|---|---|
| Old "Apply" sent `proposed_snippet` as the agent's entire `instructions` | Could wipe an agent's prompt | Removed; uploads go through `/apply` with the full, evaluated text |
| Agent propose button never sent `target_agent_id` | Cloud agents were never fixed as agents | The new card calls `/api/agent-fix/propose` with the agent id |
| `fetch_traces_raw(target_limit=…)` (argument doesn't exist) | Past successful inputs were never found | Uses `limit=` |
| Historical filter only accepted `OK` / `SUCCESS` | Normal `UNSET`-status traces were skipped | Anything not `ERROR` counts as success |
| Sweeper didn't understand `datetime` `created_at` | Deleted **every** `[TEMP-` agent, including ones in use | Reads the timestamp |
| Judge parser called `.get` on a string `output` | Crash on that response shape | Guarded |
| Token and cluster bridges never sent an agent id | Their cloud-agent findings went to the code route | Agent resolved from the trace (exact match) |
| Card state lived only in the browser | Rollback was gone after a reload | Card resumes the latest saved fix for its agent and trace |

---

## 6. Verification status

**Done:**
- Backend: **103 passed**, 5 failed. The 5 failures (`tests/test_trace_filters.py`) fail identically on the code before these changes.
- `tests/test_routes.py` and `tests/test_project_service.py` don't load (a FastAPI / Starlette version mismatch). This is also pre-existing.
- The 41 new tests cover:
  - Verdict normalisation and metric-group selection.
  - Every gate passing and failing, and each decision outcome (margin, metric drop, version change, unrecoverable failing input).
  - Candidate filtering and test-case assembly.
  - The runner's tool replay and stop-at-tool-call paths.
  - An offline GEPA run through the real adapter.
  - Propose → evaluate → auto-apply → rollback, and the 409 on a version conflict.
  - The agent resolver and the list filter.
- `ruff`: clean. `frontend-3` TypeScript: 0 errors. The new card is ESLint-clean.
- The backend boots and `/api/agent-fix/*` responds.

**Not done yet:**
- No end-to-end run against a real workspace agent. An evaluation can upload instructions to a live agent, so the target agent should be chosen deliberately (see 7.1).
- No browser test of the new card.

---

## 7. What is planned next

### 7.1 Next up
1. **Live end-to-end test:**
   - Seed a failing trace for a non-critical agent (loan workflow, seeder run 27).
   - Run the matrix from `/evaluations`.
   - Confirm the uploaded version and its message in the Mistral console, then roll back.
   - Repeat in DSPy mode.
2. **"Diagnose All" on the Tokens page:** bulk findings carry agent names but no ids, so cloud agents found there still go to the code route. Apply the same agent resolution there.
3. **Push** of this branch (done with this note).

### 7.2 Planned
- **Pytest vs. harness evaluation:**
  - Compare the `himanshu-v2` pytest engine with the current harness on the same set of fixes: pass/fail accuracy, false passes, run time.
  - Switch only if pytest is clearly better.
  - The rest-of-file guard from `23e8b0d` can be ported to the harness path independently.
- **Harness-path issues found in the audit (Route B):**
  - No repository regression test run before the automatic commit (removed in `dca59ca`; several docs still claim it).
  - A scenario with no `expected_outcome` passes automatically, and the empty placeholder scenarios can reach the automatic commit.
  - History records `verification_passed: true` even when verification failed.
  - `batch-run-pipeline` commits every item regardless of the verification result.
  - Remediation cards attach to agents by a loose substring match (`resolve_target_agent_config`). The new resolver uses exact matching and could replace it.
- **Agent flow:**
  - Inputs are tested one turn at a time; multi-turn conversations are not covered.
  - Tool replay only works where the trace recorded tool outputs.
  - Candidates that reference unknown tools are flagged, not discarded.
- **Housekeeping:**
  - `backend/.env` is tracked in git and holds API keys. Move it out of the repository and rotate the keys.
  - Fix the FastAPI / Starlette mismatch so the route tests load.
  - Mark `AGENT_INSTRUCTION_AB_TESTING_AND_UPDATE_SPEC.md` and `agent_instruction_ab_testing_plan.md` as superseded.
