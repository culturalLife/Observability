# Auto-Fix Route B — the pytest verification engine

This document describes how Auto-Fix verifies a **code fix** (Route B) now that the Vibe test
harness has been replaced by a pytest engine. It is written from the code in
`backend-pytest/backend` and covers every component, the end-to-end flow, the data each step
produces, and the safety rules that decide whether a fix may be committed.

> Route A (fixes to a Mistral cloud agent's instructions) is unchanged and is not covered
> here. See [ROUTE_A_HOW_IT_WORKS.md](ROUTE_A_HOW_IT_WORKS.md).

---

## 1. In one paragraph

A trace shows that a function in the customer's Python code misbehaved. Auto-Fix first asks
the Remediation Agent what went wrong and how to fix it, in words only. Verification then
works **test-first** in a throwaway copy of the repository. One Vibe agent (the *test author*)
writes a pytest test from the trace's recorded data, and that test has to fail on the current
code *for the same reason production failed*. The test is then made read-only and hashed. A
second Vibe agent (the *fixer*) edits only the body of the target function until the test
passes. A chain of deterministic gates (no LLM) then checks the patch. Verification never
commits. A person reviews the stored run and applies it, and one commit to `dev` lands the fix
**together with its regression test**, so the customer's test suite grows with every fix.

---

## 2. What changed compared with the Vibe test harness

| | Old: Vibe test harness (`backend/`) | New: pytest engine (`backend-pytest/backend/`) |
|---|---|---|
| Entry point | `vibe_verification_service.py` + `harness_templates/vibe_test_harness.py` | `services/autofix/verification/engine.py` (`run_verification`) |
| Where code runs | Vibe ran **directly in `LOCAL_REPO_PATH`**, the developer's checkout | A **temporary sandbox copy** of the repo; the real checkout is never touched during verification |
| Test inputs | Three synthetic input sets made up by the LLM | A **replay bundle** built from the real failing trace: span inputs, every LLM and tool call, the exception and stack trace, timings (redacted) |
| What proves the bug | The agent reported pass/fail itself | **Calibration**: a `@autofix_repro` test must fail on the unpatched code with the trace's fingerprint (same exception type and location, or an assertion for logic and latency defects). It is run twice to rule out flakiness |
| Who writes tests vs code | One agent did both | Two separate roles: **test author**, then **fixer**. Tests are frozen (read-only and hashed) before the fixer starts |
| Who decides pass/fail | LLM output parsing | **Deterministic gates**: scope, compile, signature, rest of file, diff size, import, lint, tests, regression, stability |
| Result | Pass/fail | Three levels: `reproduced_and_fixed`, `unverified_patch` (needs a person's review), `failed` |
| What gets committed | The patched file | Patched file **plus** test file, replay fixture, shared `conftest.py` (first time) and, if needed, pytest in `pyproject.toml`. All in one atomic commit |
| Test generation at propose time | Codestral generated tests during propose / batch-propose | Removed. Propose returns words only and a replay preview; tests are written only by the engine, against the real code |

Removed files: `vibe_verification_service.py`, `vibe_harness_utils.py`, `harness_templates/`,
`tests/test_vibe_verification_service.py`, `scripts/update_codestral_agent.py`.
Added: the whole `services/autofix/verification/` package, `services/autofix/apply_service.py`,
and the tests `test_pytest_engine.py`, `test_pytest_verification.py`, `test_replay_bundle.py`
and `test_apply_service.py`, which use a sample target repo and a scripted fake Vibe.

---

## 3. The end-to-end flow

```
 DETECT              PROPOSE                  VERIFY  (sandbox, pytest engine)                          APPLY / SHIP
┌───────────┐   ┌──────────────────┐   ┌─────────┬───────────┬─────────┬──────────┬───────────┬──────┐   ┌────────────┬─────────┐
│ judge     │   │ find_file()      │   │1 Prepare│2 Reproduce│3 Freeze │4 Fix     │5 Gates    │6     │   │ apply-fix  │ PR      │
│ token     │──▶│ Remediation Agent│──▶│ sandbox │ test      │ tests + │ fixer    │ 10 checks │Result│──▶│ one commit │ dev →   │
│ cluster   │   │ replay preview   │   │ replay  │ author +  │ baseline│ (≤3      │ no LLM    │ run  │   │ to dev     │ main    │
│ finding   │   │ (words only)     │   │ brief   │ calibrate │         │ attempts)│           │stored│   │ (human)    │ (human) │
└───────────┘   └──────────────────┘   └─────────┴───────────┴─────────┴──────────┴───────────┴──────┘   └────────────┴─────────┘
```

```mermaid
sequenceDiagram
    autonumber
    participant UI as frontend-3 (evaluations / VerificationPanel)
    participant API as routes/gitops.py
    participant Svc as gitops_service.py
    participant Eng as verification/engine.py
    participant SB as Sandbox (temp copy of repo)
    participant Vibe as Vibe CLI (test author / fixer)
    participant Py as pytest + autofix plugin
    participant GH as GitHub (dev branch)

    UI->>API: POST /gitops/propose-fix
    API->>Svc: propose_autofix() → fix_agent_service.propose_fix()
    Svc-->>UI: proposal (root_cause, fix in words, target file/function, replay_summary)

    UI->>API: POST /gitops/verify-fix-stream
    API->>Eng: run_verification(VerifyRequest) in a worker thread
    Eng->>SB: copy repo, link .venv, scrub secrets, install plugin, write conftest + fixture + brief
    loop up to AUTOFIX_MAX_TEST_ROUNDS
        Eng->>Vibe: author_prompt → writes tests/autofix/test_<slug>.py
        Eng->>Py: calibrate on unpatched code (run twice)
    end
    Eng->>SB: freeze tests (read-only + SHA-256 snapshot), baseline suite, import, lint
    loop up to AUTOFIX_MAX_FIX_ATTEMPTS
        Eng->>Vibe: fixer_prompt → edits only the target function
        Eng->>Py: gates (scope … regression, stability)
    end
    Eng-->>API: verdict + run_id (stored under data/autofix_runs/)
    API-->>UI: NDJSON events … then {"type":"done","result":…}

    UI->>API: POST /gitops/apply-fix {verification_run_id, reviewed_unverified}
    API->>GH: stale-base check, then blobs → tree → commit → fast-forward dev
    UI->>API: POST /gitops/generate-pr {verification_run_ids}
    API->>GH: open dev → main PR with each run's evidence table
```

---

## 4. Components

### 4.1 Where everything lives

```
backend-pytest/backend/app/
├── api/v1/routes/gitops.py              HTTP endpoints (propose, verify, verify-stream, apply, bulk-apply, PR)
├── schemas/gitops.py                    VerifyFixRequest, ApplyFixRequest, BulkFixItem, …
├── core/config.py                       AUTOFIX_* settings (section 8)
└── services/autofix/
    ├── gitops_service.py                Thin orchestrator: propose / verify / apply / bulk / PR
    ├── fix_agent_service.py             propose_fix() (Route B proposal) and create_pr_from_dev_to_main()
    ├── local_code_reader.py             find_file(), extract_callable_metadata(), _file_path_to_module()
    ├── apply_service.py                 apply_verified_run(): commits a stored run to dev
    ├── fix_history.py                   Records every step in Auto-Fix history
    ├── vibe_session_tailer.py           Streams Vibe's ~/.vibe session log as live "log" events
    └── verification/                    ── the pytest engine ──
        ├── engine.py                    run_verification(): the 6-step flow + _run_gates()
        ├── replay.py                    build_replay_bundle(), replay_summary()
        ├── redact.py                    PII/secret masking of the bundle
        ├── fingerprint.py               defect kind + "does this failure match production?"
        ├── calibration.py               classifies the author's tests on the unpatched code
        ├── prompts.py                   build_brief(), author_prompt(), fixer_prompt(), latency playbook
        ├── vibe_runner.py               the only place Vibe is launched (lock, env, timeout)
        ├── pytest_runner.py             run_pytest(), plugin install, JUnit parse, LLM summary
        ├── _autofix_plugin.py           pytest plugin copied into the sandbox
        ├── templates/conftest_autofix.py   shared fixtures committed to tests/autofix/conftest.py
        ├── sandbox.py                   create/cleanup the temp sandbox
        ├── proc.py                      subprocess with tree-kill; interpreter + pytest resolution
        ├── frozen_tree.py               SHA-256 snapshots, read-only, scope check, restore
        ├── signature_guard.py           signature invariance + "rest of file untouched"
        ├── static_checks.py             py_compile, import, ruff pyflakes, diff size
        ├── regression.py                differential PASS_TO_PASS gate
        ├── verdict.py                   levels + the result payload
        └── runs.py                      stored runs under data/autofix_runs/<run_id>/
```

### 4.2 Propose: `fix_agent_service.propose_fix()`

Read-only. It produces the **words** that verification works from:

1. **Target resolution** (`local_code_reader.find_file`). It greps the repo at
   `LOCAL_REPO_PATH` (`src/` first, then the whole repo): first for `def <step_name>`, where the
   step name is taken from the trace prerequisites (handoff steps, the patch proposal's
   `field_to_modify`, or a `` `fn(` `` reference in the diagnosis), then for the span name as a
   function name, then for the span name as a string literal. If none of these match it falls
   back to `DEFAULT_TARGET_FILE`. It returns the relative file and `callable_metadata`
   (`function_name`, `module_path`, `is_async`, …). `custom_file_path` overrides the search.
2. **Diagnosis** by the in-process `MistralRemediationAgent` (`codestral_service.diagnose_code_fix()`
   running an `agents.Agent` turn via `mistralai-agents`). It returns `root_cause`, `recommended_fix`, `patch_type` and
   `preventative_measures`. If the agent is unavailable, the diagnosis falls back to the trace
   prerequisites, then to the failing judges' reasoning, then to a generic sentence.
3. **Replay preview**: `replay_summary(build_replay_bundle(...))`, shown on the proposal card
   (exception, LLM and tool call counts, slowest child, latency type).

No code and no tests are generated here. `code_fix.before/after` are left empty and
`code_fix.description` holds the fix in words.
`batch-propose` (`batch_fix_service.py`) does the same for up to 20 errors, grouped by target file.

### 4.3 Trace replay: `replay.py` + `redact.py`

`build_replay_bundle(trace_id, failing_component, target_file, function_name)` gathers
everything a reproduction test needs. It never raises; problems go to `bundle["notes"]`.

* **Sources**: `fetch_spans_raw(trace_id)` (all pages of the observability span API) and, only
  when the span attributes carry no stack trace, `fetch_execution_otel(execution_id)`. That
  export has span events, which is where `exception.stacktrace` normally lives.
* **Failing span selection** (`select_failing_span`), in this order: a span matching the
  component that errored; the outermost span matching the component; the deepest erroring
  span; the root span.
* **Bundle shape** (`schema: autofix-replay/1`):

  | Key | Content |
  |---|---|
  | `failing_span` | name, status, duration, `error_type`, `status_message`, agent/activity name, `inputs` (from `input.*` / `gen_ai.activity.input` attributes), input/output messages, activity result |
  | `exception` | `type`, `message`, `stacktrace`, parsed `frames` [{file, line, function}], and `source` (`span_attributes`, `status_message` or `otel_event`) |
  | `llm_calls` | for every LLM descendant in call order: model, max_tokens, temperature, system instructions, input/output messages, `output_text`, finish reasons, usage, duration |
  | `tool_calls` | tool name, arguments, result, duration, error, retry attempt |
  | `timing` | failing span ms, trace ms, up to 50 children, `slowest_child`, `latency_type` (`gen_ai.latency.type`) |
  | `workflow_result`, `execution_id`, `notes` | extra context |

* **Redaction** (`redact.redact`). The bundle is committed into the customer's repo, so before
  it is saved, bearer tokens, API keys (`sk-`, `ghp_`, `AKIA…`), `password=`/`token=` values,
  e-mails, Luhn-valid card numbers, phone numbers, long hex ids and opaque base64 tokens are
  masked. The structure is kept, so a malformed JSON answer still reproduces the crash.
  Identifier keys (`trace_id`, `span_id`, `model`, `function`, …) are kept as they are.
  Strings are capped at 20,000 characters and lists at 100 items, and every cut is recorded in
  `notes`.

### 4.4 Fingerprint: `fingerprint.py`

This file decides what counts as a real reproduction. `defect_kind()` picks one of three kinds:

| Kind | When | A `@autofix_repro` test is accepted only if… |
|---|---|---|
| **crash** | the trace recorded an exception (type or stack trace) | it fails during the `call` phase with the **same exception class name**, and it is raised **from inside the target function** (frame match) or **with a matching message** (normalised, ≥ 0.6 similarity). An `AssertionError` is rejected: the original exception must propagate |
| **latency** | `timing.latency_type` is set or the category contains a latency hint (`LATENCY`, `WATERFALL`, `RETRY_STORM`, `TOKEN_BLOAT`, …) | it fails on an **assertion** (`AssertionError` / `pytest.fail`) |
| **logic** | anything else (wrong output or state) | it fails on an **assertion**; setup-type errors (`ImportError`, `NameError`, `AttributeError`, fixture errors) are rejected as "fix the test, not the code" |

For every kind, a test that passed, was skipped, errored outside the `call` phase, or **never
called the target function** (`target_calls == 0`) is rejected.

### 4.5 The pytest plugin and the shared conftest

Two pieces of code run **inside the target repo's interpreter** and use only the standard
library and pytest.

**`_autofix_plugin.py`** is copied to `<sandbox>/_autofix_support/autofix_pytest_plugin.py` and
loaded with `-p autofix_pytest_plugin`. It provides:

1. **Network block**: `socket.connect` is replaced. Loopback is allowed and everything else
   raises, so tests cannot call a live LLM or API.
2. **Target spy**: it imports `AUTOFIX_TARGET_MODULE` and wraps `AUTOFIX_TARGET_FUNCTION`
   (sync, async, staticmethod, classmethod, or dotted `Class.method`) with a counter, and
   records how many times each test called it. This is how calibration knows that a test
   exercises the code being fixed.
3. **Structured results**: `AUTOFIX_RESULTS_FILE` (`_autofix_results.json`) gets, for each
   test, its markers, outcome, phase (`when`), exception type, qualified name and message, the
   last 30 traceback frames, `longrepr` and `target_calls`. It also registers the
   `autofix_repro` and `autofix_context` markers.

**`templates/conftest_autofix.py`** is written to `tests/autofix/conftest.py` (marked
`autofix-conftest-version: 1`; a conftest the repo already owns is never overwritten) and is
committed with the first fix. Fixtures:

| Fixture | Purpose |
|---|---|
| `load_replay(name)` | loads `tests/autofix/fixtures/<name>.json` (the redacted bundle) |
| `recorded_llm(bundle_or_outputs, strict=False)` | fake Mistral/OpenAI client (`chat.complete`, `complete_async`, `chat.completions.create`, `agents.complete`) that answers with the recorded outputs in order; `.calls` keeps the kwargs and `.prompt_chars(i)` the prompt size, for token-bloat assertions |
| `fake_tracer` | OpenTelemetry-like tracer that accepts any span calls |
| `concurrency_probe(delay)` | fake async/sync I/O recording `max_in_flight`, `call_count`, `timeline`, for latency defects |
| `_autofix_block_network` (autouse) | the same network block, so the saved tests stay offline in the customer's CI |

### 4.6 Sandbox and process control: `sandbox.py`, `proc.py`

* **`create_verification_sandbox`** copies the repo into `tempfile.mkdtemp("autofix_sandbox_<id>_")`,
  leaving out `.git`, caches, `.venv`, `node_modules` and `.autofix`. It then:
  * links the repo's `.venv` into the sandbox. On Windows it uses a directory junction, which
    needs no admin rights. The virtualenv is read through and never installed into;
  * copies `.env` with `MISTRAL_API_KEY`, `GITHUB_PAT`/`TOKEN`, `DATABASE_URL`, `OPENAI_API_KEY`,
    `AWS_SECRET_ACCESS_KEY` and the other secrets replaced by `mock_redacted_for_test_sandbox`,
    and removes the same keys from the process env;
  * puts `<sandbox>/src` and `<sandbox>` at the front of `PYTHONPATH`, so the sandbox code wins
    over installed packages.
* **Cleanup** removes the junction first, because `rmtree` through a junction would delete the
  real `.venv`. If the junction cannot be removed safely, the sandbox is left in place.
* **`run_process`** merges stderr into stdout, enforces a hard timeout, and on timeout kills the
  **whole process tree** (`taskkill /T` on Windows, `killpg` elsewhere), because Vibe and pytest
  spawn children.
* **Interpreter**: `AUTOFIX_TARGET_PYTHON` if set, else the repo's `.venv` python, else the
  backend's own interpreter. **pytest resolution**: if the target interpreter has no pytest, a
  per-Python-version **pytest overlay** (`data/autofix_tools/pytest-pyX.Y`, installed with
  `uv pip install --target` or `pip --target`) is appended to `PYTHONPATH`. The customer repo
  needs no setup before its first Auto-Fix.

### 4.7 Vibe roles: `vibe_runner.py` + `prompts.py`

`run_vibe(prompt, sandbox, env, label=…)` runs `vibe -p <prompt> --workdir <sandbox> --trust
--auto-approve --max-turns N --output text`:

* It holds a **global lock**, so only one Vibe session runs at a time; concurrent sessions fight
  over the session lease on Windows.
* It puts the Mistral key, base URL and `VIBE_MODEL` back into the env. The sandbox stripped
  them, and without them Vibe falls back to a possibly stale key in `~/.vibe`.
* `vibe_session_tailer` streams the agent's reasoning and tool calls as `log` events while it
  runs.
* It is killed after `AUTOFIX_VIBE_TIMEOUT_S`.

The prompts are short because they go on the command line. The full context is in
**`.autofix/brief.md`**, which both roles are told to read first: defect, target, kind,
production exception and location, diagnosis, recommended fix, a replay summary, the available
fixtures, the exact pytest command, and (for latency defects) a **latency playbook** entry, for
example `SEQUENTIAL_IO_WATERFALL → assert probe.max_in_flight > 1`, or
`UNCONSTRAINED_GEN_DRAG → assert max_tokens is passed`. Each prompt begins with a
machine-readable header (`AUTOFIX_ROLE`, `AUTOFIX_TEST_FILE`, `AUTOFIX_ROUND`/`ATTEMPT`, …),
which the fake Vibe in the tests parses.

| Role | Writes | Key rules |
|---|---|---|
| **Test author** | only `tests/autofix/test_<slug>.py` | import the target through its module; use `load_replay` data; crash → let the exception propagate (no `pytest.raises`); logic/latency → fail on an assertion; add 1–2 `@autofix_context` tests that pass now; fake every dependency; `asyncio.run` for async; no sleeps or wall-clock asserts; never run git |
| **Fixer** | only the target file, only the body of the target function (imports may be added) | same signature, defaults, async/sync and decorators; fix the default path, no new flag, no broad `except: pass`; verify with the given pytest and `py_compile` commands; never run git |

### 4.8 Calibration: `calibration.py`

`calibrate_test_file()` runs the author's file on the **unpatched** sandbox and sorts each test:

* `@autofix_repro` → **valid** if `match_failure()` accepts it against the expected fingerprint.
* Anything else (marked `@autofix_context` or unmarked) → **valid context** if it passes **and**
  calls the target at least once.
* All valid tests are **run a second time**. A test whose result changes is discarded as flaky.

Status: `reproduced` (at least one valid repro test), `not_reproduced`, or `invalid` (nothing
collected; the collection error is reported). On a failed round, `calibration_feedback()` lists
each test as `[OK ]`/`[BAD]` with its reason, the spy import error and the end of the pytest
output. That text goes into the next author prompt.

### 4.9 Tree integrity: `frozen_tree.py`

* `snapshot_directory()` maps every file (excluding caches, `.autofix`, `_autofix_support` and
  result files) to its SHA-256 hash.
* `verify_tree_integrity(sandbox, snapshot, permitted_file)` lists every file that was modified,
  deleted or created other than the permitted one.
* `restore_tree()` undoes such changes, using files Auto-Fix wrote itself (`managed`) or the real
  repo, and deletes new files.
* `set_path_readonly()` is "layer 1" of the freeze; the hash snapshot is "layer 2".

### 4.10 Static and structural checks

* `signature_guard.verify_signature_invariance`: same async/sync, and identical parameter names
  and order (positional-only, positional and keyword-only). Adding a parameter, even with a
  default, fails.
* `signature_guard.verify_rest_of_file_untouched`: every top-level statement of the original
  file other than the target function must still be present unchanged (compared by AST dump),
  and the function keeps its decorators. New top-level statements such as imports are allowed.
  This blocks "rewrite the file down to the one function under test".
* `static_checks.compile_check`: `python -m py_compile` with the **target's** interpreter.
* `static_checks.import_check`: `importlib.import_module(module_path)`.
* `static_checks.lint_findings` / `lint_regressions`: `ruff check --select F` (pyflakes) before
  and after. Only **new** findings with runtime-crash codes block (`F821` undefined name,
  `F822`, `F823`, `F811`, `F632`, `F70x`). If ruff (or `uv tool run ruff`) is unavailable the
  check is skipped.
* `static_checks.diff_size`: added + removed lines, against `AUTOFIX_MAX_DIFF_LINES`.

### 4.11 Regression gate: `regression.py`

This is a differential **PASS_TO_PASS** check. It finds the repo's test folders (`tests/`,
`test/`, or `.` when `pytest.ini` or `[tool.pytest` exists), which **includes tests saved by
earlier Auto-Fix runs** under `tests/autofix/`. It runs them once on the unpatched code (the
baseline) and again after the patch. Only tests that **newly** fail block the fix; tests that
were already failing are ignored. The current fix's own test file is excluded here, because it
has its own gate. If the suite times out, the gate fails.

### 4.12 Verdict and stored runs: `verdict.py`, `runs.py`

| Level | Meaning | Applicable? |
|---|---|---|
| `reproduced_and_fixed` | a repro test failed like production on the old code, passes now, and every gate passed | yes |
| `unverified_patch` | no test reproduced the defect, but the patch passed every other gate | only with `reviewed_unverified=true` (a person reviewed the diff) |
| `failed` | no attempt passed the gates | never |

The result also keeps fields that older consumers read (`overall_passed`, `checks[]` with
`input_set_results`, `code_patch`, `combined_logs`), so the frontend contract did not break.

A run is stored in `backend/data/autofix_runs/<YYYYMMDDTHHMMSS-xxxxxxxx>/`:

```
run.json                 request, target, module, base_sha256 (hash of the file verified against),
                         verification_level, files[], test_file, conftest_bootstrapped,
                         stacked_on, applied (null until committed), result (without code bodies)
files/<repo path>        exactly what apply will commit: patched target (original line endings),
                         tests/autofix/test_<slug>.py, tests/autofix/fixtures/<slug>.json,
                         tests/autofix/conftest.py (first time only)
logs/                    brief.md, author_round{N}_prompt.txt / _transcript.txt / _calibration.json,
                         fixer_attempt{N}_prompt.txt / _transcript.txt / _gates.json, error.txt
```

`runs.prune()` keeps the newest `AUTOFIX_KEEP_RUNS` and never deletes an applied run. Run ids are
regex-validated and every path is checked against the run folder (no path traversal).

### 4.13 Apply: `apply_service.apply_verified_run()`

Human-approved. It refuses (HTTP **409**, `ApplyRefused`) when:

* the run is `failed`, or `unverified_patch` without `reviewed_unverified`;
* the run was already applied;
* `dev` already contains the fix;
* **stale base**: the target file on `dev` no longer hashes to the run's `base_sha256`, because
  someone changed it after verification or the local checkout differed from `dev`. You must
  re-verify; the file is never overwritten;
* the run is **stacked** on a parent run that has not been applied yet.

It then builds **one commit** with the Git Data API (blobs → tree on the head tree → commit →
`PATCH refs/heads/dev` with `force: false`, i.e. fast-forward only). The commit holds every file
of the run. The first time a conftest is bootstrapped, it also adds
`[dependency-groups] dev = ["pytest>=8"]` to `pyproject.toml` if pytest is missing and no
dependency group table exists; otherwise it adds a note asking a person to do it. The target
file is committed with the remote's line endings. The same files are written to the local
checkout when the local target still matches the base. `run.json.applied` records the commit.

`run_evidence_markdown()` renders the PR section: level, run id, duration, the summary, a
**Before fix / After fix table per test**, and a ✅/❌ line per gate. For `unverified_patch` it
adds a warning that a person reviewed the patch.

---

## 5. The engine step by step (`engine.run_verification`)

Every step sends `step` events (title, detail, `running`/`completed`/`failed`) to the stream.

### Preconditions
The repo path exists, the target file exists in it, and the `vibe` binary is found (or
`AUTOFIX_VIBE_BIN` is set). If any of these fails, the engine returns a `failed` verdict with
one failed check: `repo_access`, `target_file` or `vibe_binary_check`.

### Step 1 — Prepare
1. Create the sandbox (section 4.6).
2. If `stack_on_run_id` is set and the parent run is not applied yet, lay the parent's stored
   files over the sandbox. The new fix is then verified on top of the earlier one in the same
   file.
3. Install the pytest plugin. Resolve `function_name`/`module_path` from `callable_metadata`, or
   from `extract_callable_metadata()` on the sandbox.
4. Read the target file, remember whether it used CRLF, and rewrite it with LF, because Vibe's
   edit tool fails on CRLF.
5. Build the replay bundle (unless one was passed in), its summary (sent as a `replay` event)
   and the expected fingerprint. This also decides the `kind`.
6. Name the files: slug = `<function>_<first 8 alphanumerics of trace id>`, giving
   `tests/autofix/test_<slug>.py` and `tests/autofix/fixtures/<slug>.json`. Write the conftest
   (if needed) and the fixture, and delete any older test for the same slug.
7. Write `.autofix/brief.md` (and save it to `logs/`).

### Step 2 — Reproduce (≤ `AUTOFIX_MAX_TEST_ROUNDS`, default 3)
For each round: snapshot the tree, run the **test author**, then check scope. If the author
touched anything besides its test file, those changes are undone and the next round is told
so. If the file is missing, the round is retried with feedback. Otherwise the file is
**calibrated**, and per-test `test_result` events (`phase: "before"`) are sent. The loop stops
at the first calibrated round.

After the loop, discarded test functions are **pruned** from the file (AST-based, decorators
included), so only accepted tests survive. If nothing was accepted, the file is deleted and the
run continues **without a repro test**. It can then reach at best `unverified_patch`.

### Step 3 — Freeze and baseline
* Make the test file, the fixture and the conftest read-only, and take the frozen SHA-256
  snapshot.
* Run the **baseline** regression suite on the unpatched code, excluding the new test, with a
  timeout of 3× the pytest timeout. Record which tests already fail.
* Record `import_before` and `lint_before`.

### Step 4 — Fix (≤ `AUTOFIX_MAX_FIX_ATTEMPTS`, default 3)
Every attempt after the first starts from a clean tree: `restore_tree` back to the frozen
snapshot, and the target rewritten to the original code. The **fixer** gets the accepted test
ids, the pytest command, whether the defect was reproduced, and the previous attempt's gate
failure as feedback. Its diff is sent as a `code_patch` event.

### Step 5 — Gates (`_run_gates`), stopping at the first failure

| # | Gate | Passes when | Feedback to the fixer on failure |
|---|---|---|---|
| 1 | `changed` | the file differs from the original | "The fixer made no change (it timed out)" |
| 2 | `scope` | only the target file changed against the frozen snapshot (tests are read-only and hashed) | list of the files that were touched |
| 3 | `compile` | `py_compile` passes with the target interpreter | compiler output |
| 4 | `signature` | same parameters, order and async/sync | the added or removed parameters |
| 5 | `rest_of_file` | everything outside the function is unchanged; decorators kept | what was removed or changed |
| 6 | `diff_size` | ≤ `AUTOFIX_MAX_DIFF_LINES` (150) changed lines | "keep it under N" |
| 7 | `import` | the module still imports (skipped if it did not import before either) | import traceback |
| 8 | `lint` | no **new** blocking pyflakes finding (skipped without ruff) | the new findings |
| 9 | `tests` | every accepted repro and context test passes (skipped when nothing was reproduced) | failing tests plus the end of their tracebacks |
| 10 | `regression` | no test that passed in the baseline fails now | newly failing tests plus their tracebacks |
| 11 | `stability` | the accepted tests pass again on a second run | flaky test ids |

Each gate is sent as a `gate` event and saved in `logs/fixer_attempt{N}_gates.json`. The loop
stops at the first attempt that passes every gate.

### Step 6 — Result
* Level = `determine_verification_level(calibrated, gates_passed)`.
* Per-test rows (`before` and `after`) are sent as `test_result` events (`phase: "after"`).
* Summary: a deterministic sentence. When the patch is usable and `AUTOFIX_LLM_SUMMARY` is on,
  one `chat.complete` call to `MISTRAL_SUMMARY_MODEL` replaces it with a 1–2 paragraph PR-style
  summary; the deterministic sentence is the fallback.
* If the patch is usable, the files to commit are saved in the run, with the original CRLF line
  endings restored on the target file.
* Write `run.json`, prune old runs, and return the verdict.
* `finally`: forget the cached pytest invocation and delete the sandbox. If the engine crashes,
  it returns a `failed` verdict with `engine_error` and saves `logs/error.txt`.

---

## 6. API surface (`routes/gitops.py`)

| Endpoint | Body | What it does |
|---|---|---|
| `POST /api/gitops/propose-fix` | `ProposeFixRequest` | Route A if `target_agent_id` starts with `ag_`, else Route B proposal (section 4.2). Reviewer annotations are merged into `eval_summary` |
| `POST /api/gitops/batch-propose` | `BatchProposeFixRequest` (1–20 errors) | batched diagnoses, grouped by file, up to 4 files in parallel |
| `POST /api/gitops/verify-fix` | `VerifyFixRequest` | runs the engine synchronously and returns the verdict. An `ag_` id gets a 400 |
| `POST /api/gitops/verify-fix-stream` | `VerifyFixRequest` | same, streamed as NDJSON (see below) |
| `POST /api/gitops/apply-fix` | `ApplyFixRequest` (`verification_run_id`, `reviewed_unverified`) | commits one run to `dev`; 409 when refused |
| `POST /api/gitops/bulk-apply-fix` | `BulkApplyFixRequest` | commits several runs **in order** (a stacked fix must come after its parent), then opens **one** dev → main PR with each committed run's evidence. With a single fix it only commits |
| `POST /api/gitops/generate-pr` | `GeneratePrRequest` (`verification_run_ids`) | opens the dev → main PR and appends a "Verification" section per run |
| `GET /api/gitops/agent-status` | — | GitHub PAT and repo reachability |

`VerifyFixRequest` fields: `target_file`, `failing_component`, `trace_id`, `root_cause` (or
`verbal_diagnosis`), `actionable_fix`, `anomaly_category`, `patch_type`, `callable_metadata`,
`custom_repo_path`, `stack_on_run_id`, plus `code_fix`/`source`, which are used for history only.

**Stream events** (one JSON object per line):

| `type` | Payload |
|---|---|
| `step` | `step` (1–6), `title`, `detail`, `status` |
| `log` | `kind` (`engine` / `agent`), `message`, including Vibe's live reasoning and tool calls |
| `replay` | `summary` (the replay summary) |
| `test_result` | `phase` (`before`/`after`), `nodeid`, `role` (`repro`/`context`), `passed`, `valid`, `detail` |
| `code_patch` | `attempt`, `target_file`, `unified_diff`, `patched_code` |
| `gate` | `gate`, `name`, `passed`, `skipped`, `detail` |
| `done` | `result`: the full verdict, sent **after** history is recorded |
| `error` | `error` |

**History** (`fix_history.py`): propose → `proposal`; verify →
`verification_passed` / `verification_unverified` / `verification_failed` / `error`, with a
compact `verification` block (level, run id, gates passed/total, tests passing after the fix,
reproduced?, test file); apply → `commit`; PR → `pr`. Failures at each step are recorded as
`error` events.

---

## 7. Frontend (`frontend-3`)

* `src/api/client.ts`: `ApiVerificationLevel`, `ApiVerifyFixRequest.stack_on_run_id`,
  `reviewed_unverified` on apply and bulk items, and the NDJSON reader for `verify-fix-stream`.
* `src/components/autofix/VerificationPanel.tsx`: live view of the six steps, the replay
  summary, per-test before/after rows, the gate list and the attempt counter, plus a badge for
  each of the three levels.
* `src/routes/evaluations.tsx`: `handleVerifyGitOpsFix` calls the stream. **File-group
  verification** verifies the errors of one file one after another and passes the previous
  usable `run_id` as `stackOnRunId`, so every fix in the group stays applicable in order. Apply
  sends `reviewed_unverified` when the reviewer ticked the confirmation for an unverified patch.
* `src/routes/autofix-history.tsx`: shows the verification level in history.

---

## 8. Configuration (`app/core/config.py`, `.env`)

| Variable | Default | Effect |
|---|---|---|
| `LOCAL_REPO_PATH` | (machine path) | the customer checkout that is copied into the sandbox and grepped by `find_file` |
| `DEFAULT_TARGET_FILE` | `src/examples/ecommerce_claims/activities.py` | fallback target when nothing resolves |
| `DEFAULT_GITHUB_REPO`, `GITHUB_TOKEN`/`GITHUB_PAT` | — | where apply commits (`dev`) and PRs open (`dev → main`) |
| `AGENTS_SDK_TELEMETRY_ENABLED` | `false` | Disables `mistralai-agents` datalake analytics telemetry by default in `app/core/config.py` |
| `VIBE_MODEL`, `VIBE_API_BASE`, `MISTRAL_SERVERLESS_API_KEY` / `MISTRAL_API_KEY` | `mistral-large-4` | model, endpoint and key passed to Vibe |
| `AUTOFIX_VIBE_BIN` | `vibe` on PATH | override binary; a `.py` path runs with the backend interpreter (the tests use this for `fake_vibe.py`) |
| `AUTOFIX_MAX_TEST_ROUNDS` | 3 | test-author rounds |
| `AUTOFIX_MAX_FIX_ATTEMPTS` | 3 | fixer attempts |
| `AUTOFIX_VIBE_TIMEOUT_S` | 500 | per Vibe session (tree-killed) |
| `AUTOFIX_VIBE_MAX_TURNS` | 100 | `--max-turns` |
| `AUTOFIX_PYTEST_TIMEOUT_S` | 120 | per targeted pytest run; the regression suite gets 3× |
| `AUTOFIX_MAX_DIFF_LINES` | 150 | diff-size gate |
| `AUTOFIX_TARGET_PYTHON` | — | interpreter for the target repo (else its `.venv`, else the backend's) |
| `AUTOFIX_LLM_SUMMARY` | 1 | LLM-written summary for usable patches |
| `MISTRAL_SUMMARY_MODEL` (env) | `mistral-large-latest` | model for that summary |
| `AUTOFIX_RUNS_DIR` | `backend/data/autofix_runs` | stored runs (the pytest overlay lives beside it in `data/autofix_tools/`) |
| `AUTOFIX_KEEP_RUNS` | 100 | unapplied runs kept |
| `AUTOFIX_BLOCK_NETWORK` (sandbox env) | 1 | set to 0 to disable the plugin's network block |

---

## 9. Guarantees, in short

* **No edits to the real repo during verification**: all work happens in a temp copy, and the
  engine tests assert that the real target file is byte-identical afterwards.
* **No secrets reach agents' test runs**: they are scrubbed from the env and `.env`; only Vibe
  itself gets the Mistral key.
* **No network from tests**, in the sandbox and later in the customer's CI.
* **The test proves the bug**: it must fail like production (fingerprint), call the target,
  and give the same result twice, all before the fixer starts.
* **The fixer cannot game the test**: tests are read-only and hashed, any other file change
  fails `scope`, the signature is frozen, the rest of the file is frozen, and the diff size is
  capped.
* **No silent regressions**: a differential baseline over the repo's tests and every earlier
  Auto-Fix test.
* **No LLM in the pass/fail decision**: every gate is deterministic. The LLM only writes the
  test, the patch and an optional summary.
* **Nothing lands without a person**: apply is explicit, unverified patches need a second
  confirmation, it is fast-forward only, stale bases are refused, and stacked fixes are applied
  in order.
* **Every fix leaves a regression test behind** in `tests/autofix/`.

---

## 10. Tests for the engine itself

| File | What it covers |
|---|---|
| `tests/test_pytest_engine.py` | End-to-end runs against `tests/fixtures/autofix_target_repo` (planted defects: `assess_claim` crash on prose-wrapped JSON, `compute_payout` logic bug, `fetch_documents` sequential-I/O latency), driven by `tests/fixtures/fake_vibe.py`, a scripted Vibe stand-in that reads the prompt header. Covers: crash reproduced → fixed → stored; wrong failure reason fed back to the author; logic; latency; not reproduced → `unverified_patch`; scope, signature and regression gates; fixer timeout killed; test pruning |
| `tests/test_pytest_verification.py` | unit checks: JUnit XML parsing, the Mistral summary and its offline fallback, PR evidence markdown, signature invariance, frozen-tree tamper detection, the `rest_of_file` guard |
| `tests/test_replay_bundle.py` | span selection, call/exception capture, OTel stack-trace fallback, never-raises, stack-trace parsing, redaction, span API cursor paging, OTel flattening |
| `tests/test_apply_service.py` | one commit with fix and test, stale-base refusal, unverified needs review, failed never applied, stacked needs parent first, remote CRLF kept and pyproject bootstrapped |

Run them from `backend-pytest/backend`:

```bash
uv run --frozen --with pytest pytest tests/test_pytest_engine.py tests/test_pytest_verification.py tests/test_replay_bundle.py tests/test_apply_service.py -q
```

---

## 11. Review notes (observed while reading the code)

These are small things noticed while writing this document. None of them blocks the flow.

1. **The LLM summary is told the baseline had 0 passing tests.** `engine._summary` passes
   `regression_results={"baseline_passed": 0, …}`, so the PR-summary prompt reads "Baseline
   regression suite preserved (0 tests passed, 0 broken)". The real count is available from
   the regression gate (`total - len(failed_ids)`).
2. **A redundant expression.** `verification_level=level if level != LEVEL_REPRODUCED else
   "reproduced_and_fixed"` is a no-op, because `LEVEL_REPRODUCED == "reproduced_and_fixed"`.
3. **Edge case in stacked runs.** `restore_tree` restores modified files from `managed` or the
   real repo. A parent run's stored *test* file is in neither, so if a fixer ever modified it,
   it would not be restored, and every later attempt would fail `scope`. The read-only flag
   makes this unlikely.
4. **The network is blocked twice.** The plugin replaces `socket.connect` at configure time
   and the conftest does it again per test. That is harmless, but `AUTOFIX_BLOCK_NETWORK=0`
   only turns off the plugin's block, not the conftest's.
5. **The documentation drifts.** `docs/AUTOFIX_EXPLAINED.md` describes the same rewrite at a
   higher level. This file is the code-level reference; if they disagree, the code wins.
