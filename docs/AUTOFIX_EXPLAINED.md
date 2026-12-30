# Auto-Fix, explained from zero

This document explains what the Auto-Fix feature does and how it works, first as a short overview and then step by step. It describes the code on branch `himanshu-v2` after the pytest-engine rewrite (the Vibe test harness and the Codestral test generator are gone).

---

## Part 1 — Overview

### 1.1 What Auto-Fix is, in one paragraph

The observability app watches an AI workflow (the "target app") and notices when something goes wrong: a judge fails a trace, a token detector finds waste, or a cluster of traces shares an error. Auto-Fix takes one of those problems and repairs it. When the defect is in a Mistral agent's instructions it rewrites and scores those instructions (Route A). When the defect is in the target app's Python code (Route B) it works **test-first**, the way coding agents do: an agent writes a pytest test that fails on the current code the same way production failed, the test is locked, a second agent patches the code until the test passes, and deterministic checks make sure nothing else broke. A person then commits the fix **and its test**, so every fix grows the target repo's regression suite.

### 1.2 The 30-second picture (Route B)

```
 DETECT        PROPOSE (cloud)        VERIFY (local sandbox, pytest engine)                         SHIP (GitHub)
┌────────┐   ┌──────────────┐   ┌────────┬────────────┬────────┬─────────┬──────────────┐   ┌──────────────┬──────────┐
│ judge /│   │ Remediation  │   │ trace  │ test author│ freeze │ fixer   │ gates        │   │ commit fix + │ PR       │
│ token /│──▶│ Agent        │──▶│ replay │ writes a   │ tests  │ patches │ (no LLM)     │──▶│ test to dev  │ dev→main │
│ cluster│   │ "what + how" │   │ bundle │ repro test │        │ function│              │   │ (human)      │ (human)  │
└────────┘   └──────────────┘   └────────┴────────────┴────────┴─────────┴──────────────┘   └──────────────┴──────────┘
                words only        the repro test must fail like production before any patch is tried
```

### 1.3 The cast

| Who | What it is | Where it runs | Its one job |
|---|---|---|---|
| **Remediation Agent** | In-process `MistralRemediationAgent` (`mistralai-agents`), no tools | Backend (`agents_runtime.py`) | Say what broke and how to fix it, **in words**; also says whether the fix belongs in code or in an agent's instructions (`fix_location`) |
| **Trace replay** | `verification/replay.py` | Backend | Collect what the test needs from the trace: the failing span's inputs, every LLM call (messages in and out), tool calls, the exception and its stack trace, timings. Personal data is masked |
| **Test author** | Mistral Vibe CLI, subprocess | Sandbox copy of the target repo | Write `tests/autofix/test_<slug>.py`: a test that fails like production, plus tests that pin behaviour that must keep working |
| **Calibration** | `verification/calibration.py` + a pytest plugin | Sandbox | Run that test on the **unpatched** code and accept it only if it fails for the trace's reason |
| **Fixer** | Mistral Vibe CLI, subprocess | Sandbox | Edit only the target function until the locked tests pass |
| **Gates** | `verification/engine.py` | Sandbox | Deterministic checks of the patch: scope, compile, signature, import, lint, tests, regressions |
| **Backend** | FastAPI app in `backend/` | Local, port 8001 | Orchestrates all of the above, stores each run, talks to GitHub |
| **Frontend** | Evaluations page ("Auto-Fix Studio") | Browser | Cards, buttons, live progress |
| **GitHub** | REST API with `GITHUB_TOKEN` | github.com | Receives the commit on `dev` and the PR `dev → main` |

For batches there is also **BatchRemediationAgent** (`codestral_service.BatchRemediationAgent`): the Remediation Agent's job for several errors in one structured in-process turn.

### 1.4 The full flow

```mermaid
flowchart TD
    A["1. DETECT<br/>judge, token detector or cluster rule<br/>→ remediation card"] --> B["2. PROPOSE<br/>POST /api/gitops/propose-fix"]
    B --> C{"Fix belongs in an agent's instructions?<br/>(agent id, or fix_location = agent_instructions)"}
    C -- Yes --> RA["ROUTE A: candidate instructions,<br/>metric matrix, tested recommendation (Part 3)"]
    C -- No --> D["Remediation Agent: diagnosis + fix in words<br/>+ trace replay preview"]
    D --> G(["Person clicks: Reproduce & fix with tests"])
    G --> H["3. VERIFY — POST /api/gitops/verify-fix-stream<br/>sandbox copy + replay bundle + conftest"]
    H --> T["Test author writes tests/autofix/test_slug.py"]
    T --> CAL{"Calibration on unpatched code:<br/>repro test fails like production?"}
    CAL -- "no, rounds left" --> T
    CAL -- yes --> F["Freeze tests, run baseline"]
    CAL -- "no, rounds used up" --> F2["Freeze kept context tests;<br/>result can be at most 'needs review'"]
    F --> FX["Fixer patches the target function"]
    F2 --> FX
    FX --> GT{"Gates pass?"}
    GT -- "no, attempts left (file reset)" --> FX
    GT -- "no, attempts used" --> X["Not fixed — nothing to commit"]
    GT -- yes --> R["Run stored: patch + test + fixture"]
    R --> AP(["Person clicks: Approve & commit fix + test to dev<br/>(unverified patch: tick 'I reviewed this diff')"])
    AP --> PR(["Open pull request dev → main"])
```

### 1.5 Ideas that make the rest easy

1. **No test, no trust.** A fix is only "reproduced and fixed" when a test failed on the old code *for the same reason as production* and passes on the new code.
2. **The cloud agents never write code or tests.** The Remediation Agent describes the defect in words. Tests and patches are written by Vibe inside a sandbox where it can run them.
3. **Two agents, separated by a lock.** The test author writes the test; the test is then read-only and hashed before the fixer starts, so the fixer cannot make the test easier.
4. **Pass or fail is decided by code, not by an LLM.** pytest results come from a plugin that records each test's exception and frames; the gates are plain Python.
5. **Verification never commits.** It stores a *run*. A person commits the run, which adds the fix and its regression test to `dev` in one commit.
6. **Every fix makes the next one safer.** Saved tests in `tests/autofix/` run in the regression gate of every later fix.

### 1.6 Words used in this document

| Word | Meaning |
|---|---|
| **Target app / target repo** | The AI workflow being repaired. Its checkout is at `LOCAL_REPO_PATH` |
| **Trace, span** | A trace is one run of the workflow; a span is one step (an LLM call, a tool call, an activity) |
| **Failing component** | The span or agent that went wrong, for example `assess_claim` |
| **Proposal** | What propose-fix returns: target file and function, diagnosis, fix in words, replay preview |
| **Replay bundle** | The redacted trace data a test is built from, saved as `tests/autofix/fixtures/<slug>.json` |
| **Repro test** | A test marked `@pytest.mark.autofix_repro`: must fail before the fix and pass after |
| **Context test** | A test marked `@pytest.mark.autofix_context`: must pass before and after |
| **Calibration** | Running the new test file on the unpatched code to check the roles above |
| **Gate** | One deterministic check of a patch |
| **Run** | One verification, stored under `backend/data/autofix_runs/<run_id>/` |
| **Route A / Route B** | Route A fixes an agent's instructions; Route B fixes Python code |

---

## Part 2 — Route B in depth

### Step 0 — At backend startup

[lifespan.py](../backend/app/core/lifespan.py) initializes Spark at startup and configures `AGENTS_SDK_TELEMETRY_ENABLED=false` (in `app/core/config.py`). Diagnostic agents (`MistralRemediationAgent` and `BatchRemediationAgent` in [codestral_service.py](../backend/app/services/autofix/codestral_service.py)) run purely in-process via `mistralai-agents` (`agents.Agent`) using `CODESTRAL_MODEL` (default `mistral-medium-latest`), so no cloud agent provisioning or `.env` IDs are required.

### Step 1 — Detection: where a card comes from

| Entry point | Endpoint | What produces the card's "fix in words" |
|---|---|---|
| Evaluations page, batch scan, judge failure | `POST /api/evaluations/batch` | The Remediation Agent, once per anomaly (`generate_remediation_card`) |
| Evaluations page, batch scan, token waste | same | The token detector's built-in hint text |
| Tokens page, auto-fix on one finding | `POST /api/tokens/auto-fix` | Runs Step 2 and hands the proposal to the Evaluations page |
| Clusters page, auto-fix on one trace | `POST /api/clusters/auto-fix` | Same as above |
| Tokens page, "Diagnose All" | `POST /api/gitops/batch-propose` | Batch Remediation Agent (Part 4) |

### Step 2 — Propose: diagnosis in words + replay preview

`POST /api/gitops/propose-fix` → [gitops_service.py](../backend/app/services/autofix/gitops_service.py) → [fix_agent_service.py](../backend/app/services/autofix/fix_agent_service.py) `propose_fix`.

1. **Find the target.** [local_code_reader.py](../backend/app/services/autofix/local_code_reader.py) `find_file` maps the span to a file and function: a `def <step_name>(`, then `def <span_name>(`, then the function containing the span name as a string, then `DEFAULT_TARGET_FILE`. `custom_file_path` skips the search.
2. **Diagnose.** The Remediation Agent gets the trace id, component, category, judge scorecard and card context, and returns `root_cause`, `recommended_fix`, `patch_type`, `preventative_measures`. If it fails, the card's own text is used.
3. **Replay preview.** `build_replay_bundle` + `replay_summary` (Step 3.2) give the card a short view of the evidence: failing span, exception, number of recorded LLM/tool calls, slowest step, latency type.

No tests and no code are produced here. The proposal carries `target_file`, `callable_metadata` (function and module), `root_cause`, `verbal_fix`, `patch_type`, `replay_summary` and PR text.

### Step 3 — Verify: the pytest engine

`POST /api/gitops/verify-fix-stream` (or `/verify-fix`) → `GitOpsService.verify_autofix` → [verification/engine.py](../backend/app/services/autofix/verification/engine.py) `run_verification`. The request sends the proposal's diagnosis, fix, target file and `callable_metadata`. Agent ids are rejected (Route A has its own evaluation).

#### 3.1 Sandbox

[sandbox.py](../backend/app/services/autofix/verification/sandbox.py) copies the repo to a temp folder (without `.git`, caches, `node_modules`), links its `.venv` (a directory **junction** on Windows, which needs no admin rights; the link is removed before the folder is deleted so the real venv is never touched), copies `.env` with secrets replaced, and builds an environment without API keys. Creation failure aborts the run — it never falls back to the real repo.

The target file is rewritten with LF line endings inside the sandbox (Vibe's edit tool fails on CRLF); the original endings are restored in the stored patch.

#### 3.2 Trace replay bundle

[replay.py](../backend/app/services/autofix/verification/replay.py) uses two Mistral APIs:

| Source | What it adds |
|---|---|
| `traces.get_trace_spans` (all pages, cursor followed) | For every span: `input_messages`, `output_messages`, `system_instructions`, `tool_call_arguments`, `tool_call_result`, `request_model`, `request_max_tokens`, usage, `duration_ns`, `status_code`, `status_message`, `error_type`, and `span_attributes` (`exception.*`, `gen_ai.activity.result`, `gen_ai.latency.type`, `input.*`) |
| `workflows.executions.get_workflow_execution_trace_otel` (only when no stack trace was found) | OTel span **events**: the `exception` event with `exception.stacktrace`, and the execution's final result |

The bundle holds: the failing span (chosen by component name, preferring an erroring span) with its inputs and result; its LLM calls in order (messages in/out, model, `max_tokens`, output text); tool calls; the exception (type, message, stack trace, parsed frames); child timings, the slowest child and the latency type; notes about anything missing. [redact.py](../backend/app/services/autofix/verification/redact.py) then masks e-mail addresses, phone numbers, card numbers (Luhn-checked), API keys, bearer tokens, secrets and opaque tokens, keeping JSON structure, dates, amounts and identifiers such as function names, so a "malformed LLM output" crash still reproduces.

The bundle is written to `tests/autofix/fixtures/<slug>.json`; Auto-Fix's shared [conftest](../backend/app/services/autofix/verification/templates/conftest_autofix.py) is written to `tests/autofix/conftest.py` when the repo does not have it yet. It provides:

| Fixture | Use |
|---|---|
| `load_replay(name)` | The recorded data |
| `recorded_llm(bundle_or_outputs)` | Fake Mistral/OpenAI client answering with the recorded outputs in order; `.calls` keeps every call's kwargs |
| `fake_tracer` | Tracer that accepts any span call |
| `concurrency_probe(delay)` | Fake I/O that records how many calls overlapped (`max_in_flight`) — for latency defects |
| (autouse) | Outbound network is blocked in every test |

#### 3.3 Reproduce: the test author

[prompts.py](../backend/app/services/autofix/verification/prompts.py) gives the test author a short prompt plus `.autofix/brief.md` (diagnosis, recommended fix, replay summary, fixture API, the exact pytest command). Rules: write only the test file; import the target through its module; one or more `@pytest.mark.autofix_repro` tests that fail now for the production reason; one or two `@pytest.mark.autofix_context` tests that pass now; fake every external dependency; call async functions with `asyncio.run`; no wall-clock assertions on real work.

The defect **kind** decides what "fails for the production reason" means ([fingerprint.py](../backend/app/services/autofix/verification/fingerprint.py)):

| Kind | When | A repro test is accepted when it… |
|---|---|---|
| `crash` | the trace recorded an exception | raises the same exception type (by class name) from inside the target function, or with the trace's message — not caught by `pytest.raises` |
| `logic` | no exception (wrong result or state) | fails on an assertion in the test after calling the target |
| `latency` | a latency type or latency category | fails on a performance-contract assertion (call counts, overlap, arguments), see 3.4 |

#### 3.4 Latency defects

Latency bugs are tested by behaviour, not by timing real work. The test author gets one pattern per type from the latency ground truth ([LATENCY_REMEDIATION_GROUND_TRUTH.md](../tools/latency_tests/LATENCY_REMEDIATION_GROUND_TRUTH.md)):

| Latency type | The test asserts |
|---|---|
| `SEQUENTIAL_IO_WATERFALL`, `CASCADING_HANDOFF_DELAY` | calls overlap: `concurrency_probe(...).max_in_flight > 1` |
| `FANOUT_STRAGGLER_DELAY`, `BLOCKING_TOOL_STALL` | a slow fake past the SLA still returns within a bound (fallback / timeout) |
| `RETRY_STORM_BACKOFF` | attempts ≤ the cap, backoff applied |
| `UNCACHED_REPEATED_IO` | identical inputs hit the fake I/O once |
| `UNCONSTRAINED_GEN_DRAG` | the LLM call passes `max_tokens` / a response format |
| `TOKEN_BLOAT_LATENCY`, `HEAVY_VISION_PAYLOAD_IO` | prompt / payload size under a budget |
| `LOOP_THRASH_HANDOFF` | handoffs ≤ the cap |
| `MODEL_OVERSIZING_LLM_DELAY` | the model passed to the LLM call |

#### 3.5 Calibration

[calibration.py](../backend/app/services/autofix/verification/calibration.py) runs the test file on the **unpatched** sandbox through [pytest_runner.py](../backend/app/services/autofix/verification/pytest_runner.py), which loads the Auto-Fix plugin ([_autofix_plugin.py](../backend/app/services/autofix/verification/_autofix_plugin.py)). The plugin blocks outbound sockets, counts calls to the target function **per test**, and writes each test's markers, outcome, phase, exception type/message and traceback frames to a results file.

- A repro test is kept when `match_failure` accepts it (3.3) and it called the target.
- A context test is kept when it passed and called the target.
- Kept tests are run a second time; a test whose result changes is dropped as flaky.
- Up to `AUTOFIX_MAX_TEST_ROUNDS` (3) rounds: each rejection reason and the end of the pytest output go back to the test author.

If no repro test is accepted, the run continues with the accepted context tests (if any) and can end at best as **unverified patch**. Rejected test functions are removed from the saved file so they never enter the repo.

#### 3.6 Freeze and baseline

The test file, fixture and conftest are made read-only and the whole sandbox is hashed. The baseline is recorded on the unpatched code: the repo's tests **plus every earlier saved Auto-Fix test** (which tests already fail), whether the target module imports, and its ruff pyflakes findings.

#### 3.7 Fix: the fixer and the gates

The fixer gets the brief, the accepted test ids and the pytest command. Rules: edit only the body of the target function (imports allowed), keep the signature and decorators, fix the default path, never touch tests or run git. Each attempt starts from the original file (files from the previous attempt are removed); a gate failure is fed back. Up to `AUTOFIX_MAX_FIX_ATTEMPTS` (3).

Gates, in order (the first failure ends the attempt):

| Gate | Passes when |
|---|---|
| Code changed | the file is different |
| Scope | no other file changed or appeared (hash check; tests are read-only) |
| Compiles | `py_compile` under the target's interpreter |
| Signature unchanged | same parameters, order, async/sync |
| Only the target function changed | every other top-level statement and the decorators are identical |
| Patch size | ≤ `AUTOFIX_MAX_DIFF_LINES` changed lines (150) |
| Module imports | `import <module>` still works (when it worked before) |
| No new undefined names | no new ruff F82x/F811-type findings vs the baseline (skipped if ruff is unavailable) |
| Tests pass | every accepted repro and context test passes |
| Existing and saved tests | no test that passed in the baseline fails now |
| Stability | the accepted tests pass again on a second run |

#### 3.8 Result and run storage

| Level | Meaning | Committable |
|---|---|---|
| `reproduced_and_fixed` | a repro test failed like production and now passes; all gates passed | yes |
| `unverified_patch` | no test reproduced the failure, but the patch passed every other gate | only after a person ticks "I reviewed this diff" |
| `failed` | no attempt passed the gates | no |

The run is stored in `backend/data/autofix_runs/<run_id>/`: `run.json` (request, result, target, hash of the base file, file list), `files/` (patched target file, test file, fixture, conftest when new) and `logs/` (brief, every prompt and Vibe transcript, calibration and gate details). Old unapplied runs are pruned past `AUTOFIX_KEEP_RUNS`. An optional single LLM call writes a plain-language summary for the PR (`AUTOFIX_LLM_SUMMARY`).

**Same file, several fixes.** Verifying with `stack_on_run_id` lays an earlier, not yet applied run's files over the sandbox first, so the second fix is tested on top of the first. The file-group flow in the studio does this automatically; apply then requires the earlier run to be committed first.

#### 3.9 Live progress in the UI

The stream sends `step` (1 Prepare … 6 Result), `log` (agent reasoning, tool calls and output from [vibe_session_tailer.py](../backend/app/services/autofix/vibe_session_tailer.py)), `replay`, `test_result` (`before` from calibration, `after` from the gates), `code_patch` (per attempt), `gate`, then `done` or `error`. [VerificationPanel.tsx](../frontend-3/src/components/autofix/VerificationPanel.tsx) shows them.

### Step 4 — Ship: commit, then PR

| Button | Appears when | Endpoint | Effect |
|---|---|---|---|
| Approve & commit fix + test to dev | the run is committable | `POST /api/gitops/apply-fix` (`verification_run_id`) | One commit with all of the run's files ([apply_service.py](../backend/app/services/autofix/apply_service.py)) |
| Open pull request (dev → main) | a commit exists | `POST /api/gitops/generate-pr` (`verification_run_ids`) | PR whose body includes each run's tests (before/after) and gates |

Apply refuses (HTTP 409) when the run failed, is an unverified patch without review, was already applied, or **`dev` changed since verification** (the target file on `dev` must equal the version the run started from — the fix was tested against that code). The commit is built with the Git Data API (blobs → tree → commit → fast-forward ref update), keeps the remote file's line endings, and on the first fix also adds pytest to the `dev` dependency group of `pyproject.toml` when it is missing. The same files are written to `LOCAL_REPO_PATH` when the local file still matches the base.

```mermaid
stateDiagram-v2
    [*] --> NoProposal
    NoProposal --> Proposed: Propose code fix
    Proposed --> Verifying: Reproduce & fix with tests
    Verifying --> Proposed: not fixed, can verify again
    Verifying --> Verified: reproduced and fixed
    Verifying --> NeedsReview: patched, not reproduced
    NeedsReview --> Committed: reviewed, approve & commit
    Verified --> Committed: approve & commit
    Committed --> PROpen: open pull request
    Proposed --> [*]: Dismiss
    PROpen --> [*]
```

### Step 5 — History

Code: [autofix_history_repository.py](../backend/app/repositories/autofix_history_repository.py), [fix_history.py](../backend/app/services/autofix/fix_history.py), routes under `/api/autofix/history`, page [autofix-history.tsx](../frontend-3/src/routes/autofix-history.tsx).

**The backend writes history; the browser only reads it.** One record per fix (trace + component + category); proposing again adds an attempt; once shipped, a new proposal starts a new record.

| Status | Meaning |
|---|---|
| `proposed` | Proposed, not verified yet |
| `verification_passed` | Route B: reproduced and fixed. Route A: a candidate won |
| `verification_unverified` | Route B: patched, but no test reproduced the failure — needs review |
| `verification_failed` | Not fixed (Route A: `KEEP_ORIGINAL`) |
| `error` | The last step could not run |
| `committed` | Committed to `dev` (repo, branch, SHA, files, run id recorded) |
| `pr_open` | In a `dev → main` PR; stays here until the production check reaches a result |
| `verified_in_prod` | Crash fixes only: enough traces after the merge and wait, none with the original exception |
| `regressed` | The original exception appeared again after the merge and wait |
| `applied` / `rolled_back` | Route A: new instructions live / previous version restored |
| `dismissed` | A reviewer dismissed it |

The verification block records the level, run id, test file, gates passed and tests passing after the fix. Stored in `backend/data/autofix_history.json` (version 2).

**Production check** (`POST /api/autofix/history/check-prod`, [post_merge_verifier.py](../backend/app/services/autofix/post_merge_verifier.py)): once the PR is merged, it waits `AUTOFIX_PROD_WAIT_MINUTES` (default 60) for the deploy, then reads the component's spans that started after that point. It only decides crash fixes, by exception type. Wrong-output and latency defects leave no error on the span, so they get the verdict `cannot_confirm` and stay `pr_open`; so do crash fixes when a later failure cannot be identified.

---

## Part 3 — Route A: fixing a cloud agent instead of code

If the failing component is a Mistral agent (its id starts with `ag_`), or the Remediation Agent says the fix belongs in an agent's instructions, Route A fixes the agent's **instructions**. No Vibe, no sandbox and no GitHub.

1. **Propose** (`POST /api/agent-fix/propose`): two new instruction sets, **A** (small edit) and **B** (rewrite). The live agent is not changed.
2. **Test inputs**: the real failing input from the trace, past healthy inputs, and LLM-written variations including two *defect probes*.
3. **Evaluate** (`POST /api/agent-fix/{id}/evaluate`): Original, A and B (plus **D** in DSPy/GEPA mode) on every input, scored on the metric matrix with gates.
4. **Decide**: *Auto-apply*, *Needs review* or *Keep original*. Applying calls `beta.agents.update()`; **Rollback** restores the previous version.

Details: [ROUTE_A_HOW_IT_WORKS.md](backend/autofix/ROUTE_A_HOW_IT_WORKS.md). `verify-fix` rejects agent ids.

### Real tool replay (in progress)

Step 3 above gives a changed agent the *recorded* answer of each tool, so it cannot show that a new input works. Real tool replay runs the tool's own code in a sandbox copy of the repository. Code: [tool_replay/](../backend/app/services/autofix/tool_replay/__init__.py).

1. **Draft** (`POST /api/agent-fix/{id}/tools/draft`): find the code behind each tool. No code of the repository runs.
2. **Approve** (`PUT /api/agent-fix/{id}/tools`): a person with the approve permission accepts or corrects the list. The approval stays valid for the agent until its tools change or their code moves.
3. **Check** (`POST /api/agent-fix/{id}/tools/check`): replay the trace's tool calls and compare the answers. The clock is set to the time of the trace. `trusted` is true only when every compared tool gave the recorded answer.

Each agent run gets its own process with no API keys. Python-level guards block the network, new processes and changes to files outside the copy. They are not a container.

**Not built yet:** step 3 (*Evaluate*) does not use the real tools, and there is no screen for the tool list.

**What the trace must contain:** `gen_ai.system_instructions` and `gen_ai.tool.definitions` (JSON text) on a span with `gen_ai.agent.id`, and one span per tool call with `gen_ai.tool.name`, `gen_ai.tool.call.arguments` and `gen_ai.tool.call.result`. The `/v2/agents` API does not return the instructions and tools of agents that are defined in code.

---

## Part 4 — Batch mode

"Diagnose All" on the Tokens page sends the errors to `POST /api/gitops/batch-propose` ([batch_fix_service.py](../backend/app/services/autofix/batch_fix_service.py)): errors are grouped by target file, split into sub-batches of `AUTOFIX_BATCH_SIZE`, and each sub-batch is diagnosed in one BatchRemediationAgent conversation (files in parallel, up to 4). Proposals come back **in request order**, each with `error_index` = its position in the request, so cards always get their own proposal.

Verification is not batched: each card goes through Step 3. Cards that share a file are verified one after another, each on top of the previous fix (`stack_on_run_id`). "Bulk commit" calls `POST /api/gitops/bulk-apply-fix` with each card's run id; runs are committed in order and one PR is opened with every fix's evidence.

---

## Part 5 — Reference

### 5.1 Endpoints

| Method and path | Purpose |
|---|---|
| `POST /api/evaluations/batch` | Scan traces, run judges and detectors, return remediation cards |
| `POST /api/tokens/auto-fix`, `POST /api/clusters/auto-fix` | Turn a token finding / cluster anomaly into a proposal |
| `POST /api/gitops/propose-fix` | Step 2 (Route A or B) |
| `POST /api/gitops/verify-fix`, `POST /api/gitops/verify-fix-stream` | Step 3, single response or NDJSON stream; returns `run_id` |
| `POST /api/gitops/apply-fix` | Commit a verified run (`verification_run_id`, `reviewed_unverified`) |
| `POST /api/gitops/bulk-apply-fix` | Commit several runs, open one PR |
| `POST /api/gitops/generate-pr` | Open PR `dev → main` (`verification_run_ids` adds evidence) |
| `GET /api/gitops/agent-status` | GitHub token and repo reachability |
| `POST /api/gitops/batch-propose` | Part 4 |
| `/api/agent-fix/*` | Route A |
| `GET /api/autofix/history`, `POST /api/autofix/history/dismiss`, `DELETE /api/autofix/history/{id}` | History |

### 5.2 Settings in `backend/.env`

| Variable | Used for | Default |
|---|---|---|
| `MISTRAL_API_KEY`, `MISTRAL_BASE_URL` | `mistralai-agents`, `/v2/agents`, trace APIs, Vibe | — |
| `AGENTS_SDK_TELEMETRY_ENABLED` | Controls `mistralai-agents` datalake analytics export | `false` |
| `MISTRAL_SERVERLESS_API_KEY`, `VIBE_API_BASE`, `VIBE_MODEL` | Vibe's own endpoint and model | —, `https://api.mistral.ai/v1`, `mistral-large-4` |
| `CODESTRAL_MODEL` | Model for in-process `MistralRemediationAgent` / `BatchRemediationAgent` | `mistral-medium-latest` |
| `LOCAL_REPO_PATH` | Checkout of the target app | — |
| `DEFAULT_TARGET_FILE` | Fallback when a span cannot be located | `src/examples/ecommerce_claims/activities.py` |
| `GITHUB_TOKEN` (or `GITHUB_PAT`), `DEFAULT_GITHUB_REPO` | Commits and PRs (`owner/repo`) | — |
| `AUTOFIX_BATCH_SIZE` | Errors per batch diagnosis | `3` |
| `AUTOFIX_MAX_TEST_ROUNDS` | Test-author rounds | `3` |
| `AUTOFIX_MAX_FIX_ATTEMPTS` | Fixer attempts | `3` |
| `AUTOFIX_VIBE_TIMEOUT_S`, `AUTOFIX_VIBE_MAX_TURNS` | Per Vibe run | `500`, `100` |
| `AUTOFIX_PYTEST_TIMEOUT_S` | Per pytest run (regression suite gets 3×) | `120` |
| `AUTOFIX_MAX_DIFF_LINES` | Patch-size gate | `150` |
| `AUTOFIX_TARGET_PYTHON` | Interpreter for the target's code | its `.venv`, else the backend's |
| `AUTOFIX_TOOL_TIMEOUT_S` | Longest time for one tool call in real tool replay | `30` |
| `AUTOFIX_LLM_SUMMARY` | One LLM call for the PR summary | `1` |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | The administrator account that the first start creates | — |
| `AUTOFIX_RUNS_DIR`, `AUTOFIX_KEEP_RUNS` | Run storage and pruning | `backend/data/autofix_runs`, `100` |
| `AUTOFIX_VIBE_BIN` | Override for the Vibe CLI (tests use a scripted fake) | `vibe` on `PATH` |

### 5.3 Limits

| What | Value |
|---|---|
| Spans fetched per trace | all pages, capped at 5,000 |
| Fixture string / list size | 20,000 characters / 100 items, cuts noted in the bundle |
| Concurrent Vibe processes | 1 (global lock); a timeout kills the whole process tree |
| Worst-case verify time | 3 author rounds + 3 fix attempts × 500 s, plus pytest runs |
| Errors per batch request | 20 |

### 5.4 File map

| File | Role |
|---|---|
| [routes/gitops.py](../backend/app/api/v1/routes/gitops.py) | Propose, verify, apply, PR, batch endpoints |
| [gitops_service.py](../backend/app/services/autofix/gitops_service.py) | Route choice, verify, apply, bulk apply, PR evidence |
| [fix_agent_service.py](../backend/app/services/autofix/fix_agent_service.py) | Route B propose, `dev → main` PR |
| [apply_service.py](../backend/app/services/autofix/apply_service.py) | Commit a verified run (Git Data API, stale-base guard) |
| [codestral_service.py](../backend/app/services/autofix/codestral_service.py) | In-process remediation agents (`mistralai-agents`, single and batch) |
| [local_code_reader.py](../backend/app/services/autofix/local_code_reader.py) | Span → file and function |
| [verification/engine.py](../backend/app/services/autofix/verification/engine.py) | The flow of Step 3 and the gates |
| [verification/replay.py](../backend/app/services/autofix/verification/replay.py), [redact.py](../backend/app/services/autofix/verification/redact.py) | Replay bundle and masking |
| [verification/calibration.py](../backend/app/services/autofix/verification/calibration.py), [fingerprint.py](../backend/app/services/autofix/verification/fingerprint.py) | Accepting tests on the unpatched code |
| [verification/pytest_runner.py](../backend/app/services/autofix/verification/pytest_runner.py), [_autofix_plugin.py](../backend/app/services/autofix/verification/_autofix_plugin.py) | Running pytest and recording outcomes |
| [verification/prompts.py](../backend/app/services/autofix/verification/prompts.py), [vibe_runner.py](../backend/app/services/autofix/verification/vibe_runner.py) | Agent prompts (incl. latency playbook) and the Vibe launcher |
| [verification/regression.py](../backend/app/services/autofix/verification/regression.py), [static_checks.py](../backend/app/services/autofix/verification/static_checks.py), [signature_guard.py](../backend/app/services/autofix/verification/signature_guard.py), [frozen_tree.py](../backend/app/services/autofix/verification/frozen_tree.py), [sandbox.py](../backend/app/services/autofix/verification/sandbox.py), [proc.py](../backend/app/services/autofix/verification/proc.py) | Gates and infrastructure |
| [verification/runs.py](../backend/app/services/autofix/verification/runs.py), [verdict.py](../backend/app/services/autofix/verification/verdict.py) | Run storage and result levels |
| [verification/templates/conftest_autofix.py](../backend/app/services/autofix/verification/templates/conftest_autofix.py) | Shared fixtures shipped to the target repo |
| [observability.py](../backend/app/integrations/mistral/observability.py) | Paginated spans, OTel export with events |
| [batch_fix_service.py](../backend/app/services/autofix/batch_fix_service.py) | Batch diagnosis |
| [fix_history.py](../backend/app/services/autofix/fix_history.py), [autofix_history_repository.py](../backend/app/repositories/autofix_history_repository.py) | History |
| [evaluations.tsx](../frontend-3/src/routes/evaluations.tsx), [VerificationPanel.tsx](../frontend-3/src/components/autofix/VerificationPanel.tsx) | Auto-Fix Studio UI |
| [test_pytest_engine.py](../backend/tests/test_pytest_engine.py) + [fixtures/](../backend/tests/fixtures/) | End-to-end engine tests with a sample repo and a scripted fake Vibe |

### 5.5 What happens when something fails

| Failure | Behaviour |
|---|---|
| Remediation Agent missing or errors | Diagnosis falls back to the card's text |
| Trace cannot be fetched | The bundle is empty with a note; the test author works from the diagnosis; the run is likely `unverified_patch` |
| No stack trace in span attributes | The OTel export is asked for exception events |
| `vibe` missing, repo path or target file missing | The run fails at once with a clear check |
| Sandbox cannot be created | The run fails; the real repo is never used |
| Test file never reproduces the failure | Up to 3 rounds with feedback, then patch-only path (`unverified_patch` at best) |
| A gate fails | The file is reset; the failure is fed back; up to 3 attempts |
| Vibe times out | Its process tree is killed; the attempt counts as failed |
| The target interpreter has no pytest | pytest is installed once into `backend/data/autofix_tools/pytest-pyX.Y` and put on `PYTHONPATH`; the target venv is not changed |
| `dev` changed since verification | Apply refuses (409); verify again on the current code |
| GitHub commit errors | The card shows the error; history records `error` |

---

## Part 6 — Things that are easy to get wrong

| # | What you might assume | What the code does |
|---|---|---|
| 1 | A green result means "tests passed" | It means a test **reproduced the production failure first** and then passed. A patch without a reproducing test is shown separately as "needs review" |
| 2 | The fixer could edit the test to make it pass | Tests are read-only and hashed before the fixer starts; any change outside the target file fails the scope gate |
| 3 | Verification commits | It never does. Only "Approve & commit" does, from the stored run |
| 4 | Apply commits whatever is in the local checkout | It commits the run's own files, and only if `dev` still has the code the fix was verified against |
| 5 | Each fix is tested alone | Every earlier saved `tests/autofix` test runs in the regression gate of every later fix |
| 6 | Latency tests time real work | They assert behaviour (overlap, call counts, arguments) with small fake delays |
| 7 | The trace data goes into the repo verbatim | It is masked (contacts, keys, tokens, card numbers) and size-capped; review the fixture in the PR |
| 8 | A PR in history belongs to one fix | The `dev → main` PR carries every commit on `dev`, so every committed fix for that repo moves to `pr_open` |

---

## Part 7 — Running it on a new machine

### 7.1 The target repo

Clone the target app (for example `culturalLife/fixAgentTesting`, project `trial-workflow`) at its `dev` branch, run `uv sync` so it has a `.venv`, and point `LOCAL_REPO_PATH` at the clone's root. Apply refuses fixes verified against code that differs from `dev`, so keep the local checkout on an up-to-date `dev`.

pytest does not need to be installed in the target: if it is missing, Auto-Fix installs it once into an overlay folder. The first committed fix adds `tests/autofix/conftest.py` and pytest as a dev dependency.

### 7.2 The Vibe CLI

Install it so `vibe` is on `PATH` (`uv tool install mistral-vibe`). The backend passes the key, endpoint and model through the environment (`VIBE_MODEL`, `VIBE_API_BASE`, or `MISTRAL_BASE_URL`). `~/.vibe/config.toml` must be UTF-8 without a BOM and list providers as `[[providers]]`. Test Vibe once on its own with a one-line prompt before involving the backend.

### 7.3 `backend/.env`

Set `LOCAL_REPO_PATH` (forward slashes), `DEFAULT_GITHUB_REPO` (exactly `owner/repo`), `GITHUB_TOKEN`, `MISTRAL_API_KEY`, `MISTRAL_BASE_URL` (plus `AGENTS_SDK_TELEMETRY_ENABLED=false` by default in code). Set `ADMIN_EMAIL` and `ADMIN_PASSWORD`: without an administrator account nobody can sign in. The roles are in [AUTOFIX_PRODUCTION_PLAN.md](AUTOFIX_PRODUCTION_PLAN.md#2-part-1-sign-in). Restart the backend after editing.

### 7.4 Traces that can be fixed

Traces from `tools/trace_seeder` are synthetic: they exercise the pipeline, but their failures are not real defects in the target code. A meaningful fix needs traces produced by running the target's workflows with exceptions recorded (`span.record_exception`) and LLM/tool spans carrying their inputs and outputs.

### 7.5 What a run does outside your machine

- Calls the Mistral API (Remediation Agent, trace APIs, Vibe's model calls, optionally one summary call).
- On "Approve & commit", pushes one commit to `dev` of the GitHub repo.
- On "Open pull request", opens a PR from `dev` to `main`.
