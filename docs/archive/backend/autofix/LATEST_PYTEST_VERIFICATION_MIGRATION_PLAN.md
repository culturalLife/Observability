# Auto-Fix Verification: Migration from the Vibe Test Harness to Calibrated Pytest

| | |
|---|---|
| **Status** | Proposed |
| **Date** | 2026-10-28 |
| **Scope** | Route B verification (fixes to Python code in the target repo): `backend/app/services/autofix/` and the Auto-Fix Studio in `frontend-3` |
| **Out of scope** | Route A (cloud agent instruction fixes), which has its own dual-clone verifier |
| **Code baseline** | Local `himanshu-v3` @ `dca59ca` (test harness engine). `origin/himanshu-v2` @ `23e8b0d` adds the calibrated pytest engine in `backend/app/services/autofix/verification/` |

Paths under `backend/app/services/autofix/verification/` exist only after Phase 0 brings in `origin/himanshu-v2`.

---

## 1. Summary

Before Auto-Fix commits a code patch to `dev`, it verifies the patch. On the local branch today this works as follows:

1. Vibe agent #1 edits the target file in a sandbox.
2. The backend writes `_vibe_test_harness.py`, which runs 3 LLM-written input scenarios against the function.
3. Vibe agent #2 runs that script and reports the result.
4. On a pass, the backend commits to `dev` automatically.

Upstream `himanshu-v2` adds a second engine, **calibrated pytest**. It runs the tests on the *unpatched* code first, to prove they detect the bug. It locks the tests so they can't be edited, takes the verdict from pytest's own result file, and auto-commits only when the bug was shown to fail before the patch and pass after it.

This plan:
- makes calibrated pytest the only verifier for Route B;
- fixes the gaps that currently stop it from being trustworthy;
- ports the useful parts of the harness into it;
- retires the harness.

**Effort (rough, one engineer who knows the code):**
- About **3 days** to reach "auto-commit can be trusted": Phase 0, Phase 1, task 2.1, Phase 3 and Phase 4.
- About **7–9 days** for the full migration, including the frontend, tests, batch path and removing the harness.

---

## 2. Goal

> A code patch is accepted only on deterministic evidence that
> (a) a test reproduced the reported defect on the unpatched code,
> (b) the same test passes on the patched code, and
> (c) nothing else the tests or the repo's own suite check got worse.
> That evidence is shown to the reviewer and recorded.

| # | Objective | Measured by |
|---|---|---|
| G1 | **Correctness.** No auto-commit without a calibrated reproduction | A unit test of the commit policy; no code path commits below `reproduced_and_fixed` |
| G2 | **Determinism.** Pass or fail comes from pytest's exit code and JUnit XML only, with no LLM in the verdict | Code review; the verdict has no fallback to model output |
| G3 | **Tamper resistance.** Tests and every file other than the target can't change during patching, and this is enforced, not requested | Snapshot and read-only checks, covered by tests |
| G4 | **Honest reporting.** Every result carries a verification level, shown in the UI, PR body and history | UI and PR show the level; history records the true outcome |
| G5 | **Expressiveness.** Tests can assert *how dependencies are called* (call counts, arguments, concurrency), not only return values | Token and latency defects in the benchmark can be reproduced |
| G6 | **Efficiency.** One Vibe session per attempt instead of two | Verify duration per card |
| G7 | **Portability.** Works on the team's Windows machines without admin rights | Sandbox has a working `.venv` with no per-run environment build |

---

## 3. Why this is required

### 3.1 The harness can report "verified" when nothing was proven

| # | Problem | Where | Effect |
|---|---|---|---|
| H1 | Scenarios never run on the unpatched code | Design | A scenario that already passes before the patch still counts as evidence the fix works |
| H2 | No check that the patch changed anything | [vibe_verification_service.py](../../backend/app/services/autofix/vibe_verification_service.py#L836-L844) | An unchanged file can pass and get committed |
| H3 | A scenario with no `expected_outcome` passes automatically | [vibe_harness_utils.py](../../backend/app/services/autofix/vibe_harness_utils.py#L48-L51) | The fallback placeholder scenarios ([L669-L689](../../backend/app/services/autofix/vibe_verification_service.py#L669-L689)) have no expected outcome, so they can pass |
| H4 | The mocked LLM reply is filled with the scenario's expected values | [vibe_test_harness.py](../../backend/app/services/autofix/harness_templates/vibe_test_harness.py#L205-L212) | For functions that return parsed LLM output, which is most activities in the target repo, value assertions pass by construction |
| H5 | The harness rewrites expectations | `should_raise` override ([L512-L536](../../backend/app/services/autofix/harness_templates/vibe_test_harness.py#L512-L536)) and null-input repair ([L683-L700](../../backend/app/services/autofix/harness_templates/vibe_test_harness.py#L683-L700)) | Tests are made easier to pass at run time |
| H6 | The verdict can come from an LLM | `_parse_vibe_output` ([L456-L512](../../backend/app/services/autofix/vibe_verification_service.py#L456-L512)) | If the results file is missing, Vibe #2's own JSON is used, then a keyword search over its output |
| H7 | Vibe #2 may edit the harness | Agent 2 prompt ([L390-L391](../../backend/app/services/autofix/vibe_verification_service.py#L390-L391)) | The thing under test can change the test runner |
| H8 | Retries build on failed attempts | Attempt loop | Attempt *n* edits on top of attempt *n−1*'s failed edit |
| H9 | No regression check | The pytest gate was removed in `dca59ca` | Other code can break unnoticed. Several docs still say the gate exists |
| H10 | Can't express dependency-behaviour defects | Harness checks return values only | Token and latency defects (redundant LLM calls, oversized model, missing `max_tokens`, sequential I/O; see [LATENCY_REMEDIATION_GROUND_TRUTH.md](../../tools/latency_tests/LATENCY_REMEDIATION_GROUND_TRUTH.md)) are about how dependencies are called, so they can't be reproduced |
| H11 | Cost | 2 Vibe sessions per attempt | The second session only runs a script (up to 500 s each, up to 3 attempts) |

### 3.2 Why this matters
Verification passing leads straight to an automatic commit to the shared `dev` branch. Today, "Verified" in the UI and PR body does not mean "the bug was reproduced and fixed". Weak evidence is therefore a direct path for an unproven or wrong change to reach the team's branch, and from there a PR to `main`.

---

## 4. Why pytest, and why calibration in particular

| Property | How the calibrated pytest engine provides it |
|---|---|
| **The test detects the bug** | Calibration runs the tests on the unpatched code: repro tests must fail; happy-path and edge tests must pass. Passing tests are run twice to drop flaky ones |
| **Deterministic verdict** | JUnit XML plus exit code. No model output is read |
| **Tamper resistance** | The test file is read-only, and a SHA-256 snapshot of the whole sandbox means any change outside the target file fails the attempt |
| **Patch scope** | AST guards: the function signature can't change, and nothing outside the target function can change |
| **Clean retries** | The target file is restored before each attempt, and files a failed attempt created are removed |
| **No empty patches** | An unchanged file is a failed attempt |
| **Expressive tests** | Mocks and `assert_called_once_with`, call counts, `monkeypatch`, fixtures and async support. This is what token and latency defects need |
| **Regression check** | The repo's own suite runs before and after; only newly broken tests count |
| **Honest levels** | `reproduced_and_fixed`, `contract_tested`, `compile_and_regression_only`, `unverified`. Auto-commit only at the top level |
| **Speed** | Vibe runs the tests itself inside its session, then the backend re-runs pytest independently for the verdict. One Vibe session per attempt |
| **Longevity** | Standard tooling. Calibrated tests can later be committed into the target repo as permanent regression tests |

The key idea is **calibration**. A test that cannot fail on the broken code proves nothing about the fix. The harness has no equivalent.

---

## 5. Current state of the pytest engine (upstream `himanshu-v2`)

### 5.1 Components

| Module | Role |
|---|---|
| `verification/sandbox.py` | Copies the repo to a temp sandbox, scrubs secrets from `.env` and the environment, puts sandbox `src/` first on `PYTHONPATH` |
| `verification/calibration.py` | Runs the tests on unpatched code; classifies repro, happy and edge tests; drops flaky ones |
| `verification/pytest_runner.py` | Runs pytest as a subprocess, parses JUnit XML, and writes a one-call Mistral summary for the PR |
| `verification/_autofix_plugin.py` | pytest plugin intended to block outbound network calls and count calls to the target function |
| `verification/frozen_tree.py` | Read-only test files and the SHA-256 sandbox snapshot |
| `verification/signature_guard.py` | Signature invariance, and the rest-of-file guard added in `23e8b0d` |
| `verification/regression.py` | Compares the repo's own suite before and after the patch |
| `verification/verdict.py` | Level classification and the response shape |
| `vibe_verification_service._verify_with_deterministic_pytest` | Orchestrates calibration, up to 3 attempts, the guards and auto-commit |
| `vibe_verification_service._build_pytest_from_scenarios` | Builds a pytest file from Codestral's scenarios when no pytest code is supplied |
| `config.AUTOFIX_VERIFY_ENGINE` | `pytest` (default) or `legacy` |
| `codestral_service` prompt rule 9 | Asks Codestral to also write `pytest_test_code` |
| `frontend-3` `VerificationPanel.tsx` | Verification-level badges and the AI summary |

### 5.2 Gaps that must be closed

| ID | Gap | Effect | Evidence |
|---|---|---|---|
| P1 | `pytest_test_code` is produced at propose time but **dropped before verify** | Verify always uses the scenario-built tests, the weakest form | `VerifyFixRequest`, `routes/gitops.py`, `GitOpsService.verify_autofix` and the frontend payload never mention it |
| P2 | The cloud Codestral agent only gets the new prompt and tools if `scripts/update_codestral_agent.py` is run | Codestral may not write pytest code at all | Instructions live in the cloud agent, not in the request |
| P3 | The plugin is **never loaded** | No network blocking and no call counting; "target was called" can't be enforced | No `-p`, `conftest.py` or `PYTEST_PLUGINS` anywhere in the backend |
| P4 | Scenario-built tests pass raw dicts, mock nothing, and check types only (no values) | On the target repo's Pydantic-typed, LLM-calling activities, tests fail for the wrong reason (AttributeError on a dict, auth errors) | `_build_pytest_from_scenarios` |
| P5 | Calibration accepts a repro failure of **any** kind | A wrong-reason failure counts as "reproduced". Vibe could then make the test pass by converting dicts or swallowing exceptions, and that result would be auto-committed | `calibrate_test_suite` |
| P6 | Discarded tests still run after the patch; roles come from substrings of the test name | False failures; tests get the wrong role (`test_invalid_x` reads as "happy") | `calibrate_test_suite`, post-patch `run_pytest_suite` |
| P7 | The regression gate passes when it can't run (timeout or no JUnit file). Discovery misses root-level `test_*.py` | On `trial-workflow` it selects `test/` (0 collectable tests) and misses `test_ecommerce_claims.py`, so it checks nothing | `regression.py` |
| P8 | `.venv` is linked with `os.symlink`, which fails on Windows without the symlink privilege | No `.venv`, so `uv run` builds a fresh environment per sandbox: **42 s cold, 10 s warm**, against a 45 s calibration timeout | Measured 2026-10-28 (Appendix A) |
| P9 | A Vibe timeout is not caught (400 s); no live log tailer | The whole verification errors out; the Vibe process keeps running; the UI console is blank | `_verify_with_deterministic_pytest` |
| P10 | The patched file is copied into the local repo even at `contract_tested`; manual apply commits whatever the local file contains | Unreviewed changes land in the developer's checkout | Copy-back block; `apply_fix` reads the local file |
| P11 | The rest-of-file guard rejects edits to existing import lines, and the Vibe prompt doesn't mention the guard | Attempts are wasted on fixable scope violations | `verify_rest_of_file_untouched`, `_build_antigravity_patching_prompt` |
| P12 | `uv run` inside the sandbox can sync, and so modify, a linked host `.venv` | Host environment drift (the legacy engine shares this risk) | Prompt and runner use `uv run` |
| P13 | The legacy engine still auto-commits; the frontend history always records `verification_passed: true` | The policy can be bypassed, and history is wrong | Legacy loop; [evaluations.tsx](../../frontend-3/src/routes/evaluations.tsx#L620-L625) |
| P14 | `verify_batch_with_vibe` lets Vibe judge its own work with no harness | The batch pipeline's evidence is weak | `batch_fix_service.run_parallel_batch_pipeline` |
| P15 | No tests for calibration, the scenario builder, the plugin, the regression gate, or the end-to-end flow | Regressions in the verifier go unnoticed | `tests/test_pytest_verification.py` covers helpers only |

---

## 6. Target outcome

### 6.1 Flow after migration

```mermaid
flowchart TD
    A["Proposal: diagnosis, scenarios, pytest_test_code"] --> B["Sandbox copy<br/>.venv junction, secrets scrubbed, plugin and support module added"]
    B --> C["Write tests/autofix/<br/>Codestral test file + scenario test file"]
    C --> D["Calibrate on unpatched code (twice)<br/>roles from markers, valid failure reasons, target-call check"]
    D --> E["Freeze: tests read-only, SHA-256 snapshot,<br/>baseline run of the repo's own suite"]
    E --> F["Attempt n: restore target file,<br/>Vibe patches and runs the tests itself"]
    F --> G{"Deterministic checks:<br/>file changed? scope, py_compile,<br/>signature, rest of file"}
    G -- fail, attempts left --> F
    G -- pass --> H["Backend runs calibrated tests by node ID,<br/>then the regression gate"]
    H -- fail, attempts left --> F
    H -- pass --> I{"Verification level"}
    I -- reproduced_and_fixed --> J["Copy back to local repo,<br/>auto-commit to dev, PR evidence"]
    I -- contract_tested --> K["Human may approve and commit,<br/>with a warning"]
    I -- unverified --> L["Nothing written"]
    F -- 3 attempts used --> L
```

### 6.2 Verification levels and commit policy

| Level | Meaning | Auto-commit | Manual commit | Copy-back to local repo |
|---|---|---|---|---|
| `reproduced_and_fixed` | ≥1 repro test failed before the patch **for a valid reason** and passes after; ≥1 happy-path or edge test passed both before and after; regression gate `passed` or `not_applicable` | Yes | — | Yes |
| `contract_tested` | No valid reproduction, but the calibrated happy-path and edge tests pass after the patch and the regression gate passed | No | Yes, after an explicit warning | Only on manual apply |
| `compile_and_regression_only` | No usable tests; the file compiles and the regression gate passed | No | No | No |
| `unverified` | Any check failed, or the attempts ran out | No | No | No |
| `legacy_harness` | Result from `AUTOFIX_VERIFY_ENGINE=legacy` during rollout | No | No | No |

### 6.3 Success criteria

| ID | Criterion |
|---|---|
| SC1 | No code path commits below `reproduced_and_fixed` (asserted by unit tests) |
| SC2 | Benchmark run (Phase 9) completed. Every `reproduced_and_fixed` diff reviewed by a human as correct; the control scenario never reaches `reproduced_and_fixed` |
| SC3 | On a Windows machine without symlink privilege, verification uses the host `.venv` through a junction, with no per-run environment build |
| SC4 | The UI, PR body and history all show the level, calibration details and regression status |
| SC5 | Median verify time per card is no worse than the legacy engine on the same benchmark cards |

Calibration rate (the share of cards where a valid repro is found) is **recorded as a baseline** in the first benchmark. No target is set until it has been measured.

---

## 7. Implementation plan

Each task lists the file, the change and how to tell it's done. Sizes: **S** is under half a day, **M** is about half a day to a day.

### Phase 0: Bring the pytest engine into the working branch (S, about 0.5 day)

| # | Task | Details |
|---|---|---|
| 0.1 | Protect local work | Commit or stash the uncommitted Route A work: `routes/agents.py`, `agent_verification_service.py`, `prompt_optimizer_service.py`, `AgentPromptFixCard.tsx`, `gitops_service.py`, `client.ts`, `queries.ts`, `evaluations.tsx`, `lifespan.py`, the new docs |
| 0.2 | Clear the untracked collision | Move aside `frontend-3/package-lock.json`. Upstream adds the same path and it blocks the merge |
| 0.3 | Merge upstream | Local `himanshu-v3` is 5 commits behind and 0 ahead of `origin/himanshu-v2`, so a fast-forward works, then re-apply the local work. A dry run on 2026-10-28 found **2 conflicts**, both in `GitOpsService._propose_agent_fix`: keep the prompt-optimizer version, and optionally keep upstream's `proposed_agent_update` key. `client.ts`, `evaluations.tsx` and `.env` merge cleanly |
| 0.4 | Make the engine choice visible | Add `AUTOFIX_VERIFY_ENGINE=pytest` to `backend/.env.example` and `.env` |
| 0.5 | Update the cloud agents | Run `backend/scripts/update_codestral_agent.py`. Extend it to also update `BatchCodestralAgent` (needed in Phase 2). Record the agent versions |
| 0.6 | Smoke test | Run `backend/tests/test_pytest_verification.py` and `test_vibe_verification_service.py` |

**Done when:** the branch builds, the existing tests pass, and the Codestral cloud agent lists 6 tools.

### Phase 1: Make the engine run reliably on Windows (S–M, 0.5–1 day). Closes P8, P9, P12

| # | Task | File | Change |
|---|---|---|---|
| 1.1 | `.venv` via junction | `verification/sandbox.py` `create_verification_sandbox` | On Windows, link with `cmd /c mklink /J <sandbox>/.venv <repo>/.venv`, the same approach as the legacy `_create_sandbox`. Use `os.symlink` on POSIX. If linking fails, **raise** rather than continue silently; allow a per-run environment build only with `AUTOFIX_ALLOW_SANDBOX_ENV_BUILD=1` |
| 1.2 | Safe cleanup | `cleanup_verification_sandbox` | Remove the junction with `os.rmdir` before `shutil.rmtree`. Python ≥ 3.8 doesn't follow junctions in `rmtree`, but explicit removal is cheap insurance. Add a test that the host `.venv` survives cleanup |
| 1.3 | Don't mutate the host environment | `sandbox.py`, `_build_vibe_env`, Vibe prompt | Set `UV_NO_SYNC=1` and `UV_FROZEN=1` in the sandbox and Vibe environments; use `uv run --no-sync` in the prompt. The runner already prefers `.venv/Scripts/python.exe -m pytest` |
| 1.4 | Handle Vibe timeouts | `_verify_with_deterministic_pytest` | Catch `subprocess.TimeoutExpired`, kill the process tree (`taskkill /T /F /PID <pid>` on Windows, process group kill on POSIX), record "attempt timed out" as feedback, continue to the next attempt. Configurable via `AUTOFIX_VIBE_TIMEOUT_S` (default 400) |
| 1.5 | Live logs | same | Start `_tail_vibe_session_events` around each Vibe call, as the legacy loop does. Emit `step` events for calibration, each attempt, the checks and the regression gate |
| 1.6 | Configurable test timeouts | `pytest_runner`, `calibration`, `regression` | `AUTOFIX_PYTEST_TIMEOUT_S` (default 90) and `AUTOFIX_REGRESSION_TIMEOUT_S` (default 300) |

**Done when:**
- On a Windows machine without symlink privilege, the sandbox has a working `.venv` junction and calibration starts with no environment build.
- A forced timeout leaves no `vibe` processes behind.
- Hashes of sample files in the host `.venv` are unchanged after a run.

### Phase 2: Make the tests real (M, 1–1.5 days). Closes P1, P2, P4

**2.1 Plumb `pytest_test_code` end to end (S)**

| File | Change |
|---|---|
| `backend/app/schemas/gitops.py` | `VerifyFixRequest.pytest_test_code: Optional[str] = None` |
| `backend/app/api/v1/routes/gitops.py` | Pass it in both `/gitops/verify-fix` and `/gitops/verify-fix-stream` |
| `backend/app/services/autofix/gitops_service.py` | Add the parameter to `verify_autofix` and forward it to `verify_patch_with_vibe`, which already accepts it |
| `frontend-3/src/api/client.ts` | `pytest_test_code?: string` on `ApiProposeFixResponse` and `ApiVerifyFixRequest` |
| `frontend-3/src/routes/evaluations.tsx` | In `handleVerifyGitOpsFix`, add `pytest_test_code: currentProposal?.pytest_test_code` to the payload. Bridge proposals from Tokens and Clusters go through the same propose call, so they're covered |
| `codestral_service.py` (batch) | Add `pytest_test_code` per error to `BATCH_CODESTRAL_AGENT_SYSTEM_PROMPT`; copy it into each proposal in `batch_fix_service.propose_fix_batch`; update the batch cloud agent with the script from 0.5 |

**2.2 Validate generated test code before using it (S).** New `verification/test_validation.py`:
- `ast.parse` must succeed;
- there must be at least one test with the repro role (Phase 3.2);
- the file must not define pytest hooks or a `conftest`.

If it fails, record a `codestral_tests_rejected` check with the reason and continue with the scenario tests only.

**2.3 Use both test sources (S).** Write two files:
- `tests/autofix/test_autofix_agent_<run>.py`, the Codestral-written tests;
- `tests/autofix/test_autofix_scenarios_<run>.py`, built from the scenarios.

Calibrate the whole directory. Usable tests may come from either file.

**2.4 Test support module (M).** New `verification/_autofix_test_support.py`, using only the standard library and pytest. It is copied to the sandbox root before the snapshot, made read-only, and imported by the scenario tests. It is ported from the harness **without its shortcuts**:

| Function | Ported from | Change versus the harness |
|---|---|---|
| `coerce_kwargs(fn, raw_inputs)` | `_coerce_arg`, type-hint resolution | Same behaviour: dict to Pydantic model or dataclass, lists of models, `Optional` unwrapping, string annotations |
| `infra_args(fn, should_raise)` | Client and tracer injection | Same, including the exploding mock when `should_raise` |
| `patch_llm_sdk(monkeypatch, response)` | `_setup_auto_mocks` SDK targets | The mocked reply comes from the scenario's new optional `mocked_llm_response` field, or from the return model's schema defaults. **Never from `expected_outcome`** (fixes H4) |
| `check_outcome(result, outcome)` | `_validate_expected_outcome` | Keeps value, enum and domain-failure checks. **Removes the auto-pass**: a scenario without `expected_outcome` gets role `smoke` and counts towards no level (fixes H3) |
| `call(fn, kwargs)` | Harness invocation | Handles sync and async functions |

Rewrite `_build_pytest_from_scenarios` to use this module and to emit role markers (Phase 3.2). Drop the harness's `should_raise` override and null repair (H5). Scenarios that need them are rejected at calibration instead of being quietly adjusted.

**2.5 Tighten the Codestral prompt, rule 9 (S)**, pushed with the update script:
- Mark tests with `@pytest.mark.autofix_repro`, `@pytest.mark.autofix_happy` or `@pytest.mark.autofix_edge`.
- The repro test must assert the specific defective behaviour: a wrong value, a wrong call count or argument, or the exception type from the trace's error fingerprint. On the current code it must fail with `AssertionError` or that exception type.
- For token and latency defects, assert dependency usage through mocks: `call_count`, model name, `max_tokens`, concurrent rather than sequential awaits.
- Mock all network access with `monkeypatch` or `patch`; never rely on real keys.
- Build Pydantic inputs explicitly. When the function parses LLM output, add `mocked_llm_response` to the scenario.

**Phase 2 is done when:** on `trial-workflow`, for `evaluate_compliance_and_policy` (which has a hand-written test to compare against) and 3 latency scenarios, the generated tests import and run on the unpatched code with no wrong-reason errors (AttributeError on a dict, auth errors, network errors).

### Phase 3: Make calibration and the verdict honest (M, about 1 day). Closes P3, P5, P6, P10, part of P13

| # | Task | File | Change |
|---|---|---|---|
| 3.1 | Load the plugin | `sandbox.py`, `pytest_runner.run_pytest_suite` | Copy `_autofix_plugin.py` to the sandbox root before the snapshot; add `-p _autofix_plugin` to every pytest command. The sandbox root is already on `PYTHONPATH`. A test asserts that connecting to a public host fails with `[AutofixSecurity]` |
| 3.2 | Roles from markers | `_autofix_plugin.py`, `calibration.py` | The plugin registers the three markers and, in `pytest_collection_modifyitems`, writes `{nodeid: role}` to `_autofix_spy_results.json`. Fallback is the name **prefix** `test_repro_`, `test_happy_`, `test_edge_`, never a substring. A test with no role is not usable |
| 3.3 | The target must be called | `_autofix_plugin.py`, `calibration.py` | A `pytest_runtest_call` hook wrapper records target calls per node ID. Calibration discards any test that never called the target |
| 3.4 | Only valid reproduction reasons count | `calibration.py`, new `classify_failure()` | **Valid**: `AssertionError`, or an exception type matching the trace's error fingerprint (from the proposal and `build_trace_tree_context`). **Invalid**: `ImportError`, `ModuleNotFoundError`, `NameError`, `SyntaxError`; a `TypeError` from the call signature ("unexpected keyword argument", "missing … required positional argument"); `AttributeError` on a `'dict' object`; `[AutofixSecurity]` network blocks; JUnit `<error>` entries (fixture or collection errors). Store `repro_reason` per test |
| 3.5 | Run only calibrated tests after the patch | `_verify_with_deterministic_pytest` | Pass the usable node IDs explicitly. Discarded tests are reported but neither block nor count |
| 3.6 | Compute the level in one place | `verdict.determine_verification_level` | Replace the inline `"reproduced_and_fixed" if calibrated else "contract_tested"` with the policy in §6.2. `overall_passed` means the level is at least `contract_tested` |
| 3.7 | Copy-back and commit policy | `_verify_with_deterministic_pytest`, `GitOpsService.apply_autofix`, `fix_agent_service.apply_fix` | Copy into the local repo only at `reproduced_and_fixed`. Manual apply commits `verification_evidence.patched_code` when present, not the local file, and is refused for `unverified` |
| 3.8 | Neutralise the legacy engine | Legacy loop in `verify_patch_with_vibe` | Under `AUTOFIX_VERIFY_ENGINE=legacy`, never auto-commit, and return level `legacy_harness` |

**Done when:**
- Unit tests cover every failure classification.
- A repro that fails with `ImportError` doesn't calibrate.
- The control scenario (latency scenario 12, "Clean Optimal Baseline") never reaches `reproduced_and_fixed`.

### Phase 4: A regression gate that fails closed (S, about 0.5 day). Closes P7

| # | Change |
|---|---|
| 4.1 | Gate status is one of `passed`, `failed`, `not_applicable`, `unavailable`. A timeout, a missing JUnit file, or an exit code other than 0, 1 or 5 means `unavailable`. Exit code 5 (no tests collected) means `not_applicable` |
| 4.2 | Policy: if the baseline ran but the post-patch run is `unavailable`, the gate has `failed`. If the baseline is `unavailable`, the level is capped at `contract_tested` (no auto-commit) and the UI says so |
| 4.3 | Discovery: honour `testpaths` from `pytest.ini`, `pyproject.toml` `[tool.pytest.ini_options]`, `setup.cfg` and `tox.ini`. Otherwise use `tests/`, `test/` and root-level `test_*.py` / `*_test.py`, skipping dot-directories, `.venv` and `tests/autofix`. Override with `AUTOFIX_REGRESSION_PATHS` |
| 4.4 | Target-repo note: `trial-workflow`'s `test_ecommerce_claims.py` is an `async def` test, and pytest can't run it without an async plugin. It fails the same way before and after, so the comparison is unaffected, but it adds no protection. Recommend adding `pytest-asyncio` to that repo's dev dependencies (a change outside this repo) |

**Done when:** tests cover each status, and on `trial-workflow` the gate discovers `test_ecommerce_claims.py`.

### Phase 5: Scope rules Vibe can follow (S, about 0.5 day). Closes P11

| # | Change |
|---|---|
| 5.1 | `_build_antigravity_patching_prompt` states the enforced rules: change only the target function's body; new helpers and imports are allowed as new top-level statements; test files and the support module are read-only; use `uv run --no-sync`; create no files except `_apply_patch.py` |
| 5.2 | `verify_rest_of_file_untouched`: allow an existing `import` or `from x import …` to be replaced by one that imports a superset of names from the same module |
| 5.3 | Decision D1 (§11): whether to allow edits to functions the target calls in the same file, listed explicitly as `allowed_functions` in the proposal |
| 5.4 | Retry feedback includes the failing test name, the assertion message, any guard violation, and an excerpt of the target function's current source |

**Done when:** adding `Optional` to an existing `typing` import passes the guard, and rewriting an unrelated function fails with a clear message.

### Phase 6: Frontend and reporting (S–M, 0.5–1 day). Closes the rest of P13

| # | File | Change |
|---|---|---|
| 6.1 | `evaluations.tsx` | Payload change from 2.1 |
| 6.2 | `VerificationPanel.tsx` | Show the level badge (exists upstream), a calibration table (test, role, before, after, reason or discard reason), the regression status, and the generated test file's content. Return `test_files` in the verdict for this |
| 6.3 | `evaluations.tsx` card actions | `reproduced_and_fixed`: already committed, show "Open PR". `contract_tested`: "Approve & commit to dev (bug not reproduced)" behind a confirmation. `unverified`: no commit buttons |
| 6.4 | `evaluations.tsx`, `schemas/autofix_history.py`, repository | Record `verification_passed: res.overall_passed` and `verification_level`; status `verified` only on a pass, otherwise `verification_failed`. This fixes the bug where `true` is always written |
| 6.5 | `gitops_service._verification_evidence_markdown`, `pytest_runner.summarize_test_results_with_mistral` | Put the level and calibration summary in the PR body. The fallback summary must not claim "zero regressions" when the gate was `not_applicable` or `unavailable` |
| 6.6 | `evaluations.tsx` stepper | Map the calibration, attempt, check and regression events to the stepper |

**Done when:** UI states match §6.2, and history entries show the true outcome.

### Phase 7: Batch paths (S, about 0.5 day). Closes P14

| # | Change |
|---|---|
| 7.1 | The UI batch flow already verifies each card through `handleVerifyGitOpsFix`, so 2.1 covers it. Cards targeting the same file already run one after another. Because copy-back happens only at `reproduced_and_fixed`, `contract_tested` fixes don't stack on each other; document this in the UI tooltip |
| 7.2 | `run_parallel_batch_pipeline` (`/gitops/batch-run-pipeline`, not wired into the UI): replace `verify_batch_with_vibe` with `_verify_with_deterministic_pytest` run per proposal, one at a time within each file group. Apply only `reproduced_and_fixed`; upstream's gate currently also accepts `contract_tested` |

**Done when:** the batch pipeline never commits below `reproduced_and_fixed`.

### Phase 8: Tests (M, about 1 day). Closes P15

**Unit tests** (no network, no Vibe):
- Calibration: markers, prefixes, valid and invalid reasons, flaky detection, target-call check.
- Plugin: run pytest in a temp fixture project and assert the network block, call counts and role map.
- Regression gate: each status, including timeout → `unavailable` and exit 5 → `not_applicable`.
- Sandbox: junction create and cleanup leave the host `.venv` intact (Windows-only; skipped on POSIX).
- Support module and builder: Pydantic coercion, async, mocked LLM reply from `mocked_llm_response`, value checks, no auto-pass.
- Guards: including the import-superset rule.
- Commit-policy matrix: `apply_fix` is called only at `reproduced_and_fixed` (mock `apply_fix`).

**Integration tests** (no LLM calls):
- Add a fixture target repo under `backend/tests/fixtures/sample_target_repo/` with a known bug.
- Add a configurable `AUTOFIX_VIBE_BIN` so a stub script can stand in for Vibe and apply a scripted patch.
- Run `_verify_with_deterministic_pytest` end to end:

| Scenario | Expected result |
|---|---|
| Correct fix | `reproduced_and_fixed` |
| No-op patch | `unverified` |
| Patch that edits the test file | Scope violation |
| Patch that swallows the exception | Fails the repro, because the repro asserts behaviour |
| Repo with no bug | No calibration, never `reproduced_and_fixed` |

### Phase 9: Rollout and harness retirement (M, about 1–1.5 days spread over 2 weeks)

| # | Step |
|---|---|
| 9.1 | **Benchmark** before switching the team over. Run propose and verify on: the 11 defect scenarios plus the control in `tools/latency_tests/` (ground truth in `LATENCY_REMEDIATION_GROUND_TRUTH.md`), and the seeded failing runs in `tools/trace_seeder/runs/` (`02_kyc_broken`, `13_docext_failing`, `21_docext_failing`, `23_loan_broken`, `18_loan_degrading`). Per case, record: level, calibration result and reasons, attempts, duration, and a human review of the diff (correct, overfit to the test, or wrong). Run the legacy engine (with auto-commit off, per 3.8) on the same cases for comparison |
| 9.2 | **Go-live** when SC1–SC5 hold |
| 9.3 | **Escape hatch**: keep `AUTOFIX_VERIFY_ENGINE=legacy` (no auto-commit) for 2 weeks after go-live |
| 9.4 | **Remove the harness**: `harness_templates/vibe_test_harness.py`, `vibe_harness_utils.py` (after porting), `_generate_test_harness`, `_build_vibe_testing_prompt`, `_parse_vibe_output`, the legacy loop in `verify_patch_with_vibe`, the legacy `_create_sandbox`, `verify_batch_with_vibe`, `run_vibe_verification_batch`, `run_vibe_batch`, the harness-specific `[PASS] Scenario` parsing in `vibe_session_tailer.py`, and the harness tests in `test_vibe_verification_service.py` (move the validations worth keeping to support-module tests). Drop `VERIFY_UV_PATH` if nothing uses it |
| 9.5 | **Docs**: update `AUTOFIX_EXPLAINED.md`, `docs/backend/autofix/AUTOFIX_SERVICE_DEEP_DIVE_AND_AUDIT.md`, `docs/AUTONOMOUS_AUTOFIX_AND_ANTIGRAVITY_BLUEPRINT.md` and the README, which describe the harness or claim a pytest gate that doesn't exist |
| 9.6 | **Optional later** (D3): commit the calibrated test file into the PR as a permanent regression test |

---

## 8. File change inventory

| File | Phases |
|---|---|
| `backend/app/services/autofix/verification/sandbox.py` | 1, 3 |
| `backend/app/services/autofix/verification/pytest_runner.py` | 1, 3, 6 |
| `backend/app/services/autofix/verification/calibration.py` | 1, 3 |
| `backend/app/services/autofix/verification/_autofix_plugin.py` | 3 |
| `backend/app/services/autofix/verification/regression.py` | 1, 4 |
| `backend/app/services/autofix/verification/verdict.py` | 3 |
| `backend/app/services/autofix/verification/signature_guard.py` | 5 |
| `backend/app/services/autofix/verification/test_validation.py` (new) | 2 |
| `backend/app/services/autofix/verification/_autofix_test_support.py` (new) | 2 |
| `backend/app/services/autofix/vibe_verification_service.py` | 1, 2, 3, 5, 7, 9 |
| `backend/app/services/autofix/codestral_service.py` | 2 |
| `backend/app/services/autofix/fix_agent_service.py` | 3 |
| `backend/app/services/autofix/gitops_service.py` | 0, 2, 3, 6 |
| `backend/app/services/autofix/batch_fix_service.py` | 2, 7, 9 |
| `backend/app/services/autofix/vibe_session_tailer.py` | 1, 9 |
| `backend/app/schemas/gitops.py`, `backend/app/schemas/autofix_history.py` | 2, 6 |
| `backend/app/api/v1/routes/gitops.py` | 2 |
| `backend/app/core/config.py`, `backend/.env.example` | 0, 1, 4 |
| `backend/scripts/update_codestral_agent.py` | 0, 2 |
| `backend/tests/…` and `backend/tests/fixtures/sample_target_repo/` (new) | 8 |
| `frontend-3/src/api/client.ts` | 2, 6 |
| `frontend-3/src/routes/evaluations.tsx` | 2, 6 |
| `frontend-3/src/components/autofix/VerificationPanel.tsx` | 6 |
| Removed in Phase 9: `harness_templates/vibe_test_harness.py`, `vibe_harness_utils.py` | 9 |

---

## 9. Effort and sequencing

| Phase | Size | Depends on |
|---|---|---|
| 0 Bring in upstream | 0.5 d | — |
| 1 Windows reliability | 0.5–1 d | 0 |
| 2 Real tests | 1–1.5 d | 0 (2.1 is independent of 1) |
| 3 Honest calibration and verdict | 1 d | 2.4 for markers in the scenario tests |
| 4 Regression gate | 0.5 d | 1 |
| 5 Scope rules | 0.5 d | 0 |
| 6 Frontend and reporting | 0.5–1 d | 2.1, 3.6 |
| 7 Batch paths | 0.5 d | 3 |
| 8 Tests | 1 d | 1–4 (written alongside) |
| 9 Benchmark, rollout, removal | 1–1.5 d over 2 weeks | 1–8 |

**Minimum path to trustworthy auto-commit:** Phase 0, Phase 1, task 2.1, Phase 3 and Phase 4, about 3 days. Until then, keep auto-commit disabled (task 3.8 can be done first, on its own, as a quick safety step).

**Full migration:** about 7–9 days.

---

## 10. Risks and mitigations

| Risk | Mitigation |
|---|---|
| LLM-written tests are weak or wrong | Calibration, valid-reason classification, marker roles, the target-call check, and the generated test file shown to the reviewer |
| **Overfitting**: Vibe sees the tests and games them (for example converting dicts or swallowing exceptions) | Tests receive properly typed inputs from the support module; repro tests assert behaviour or exception type; signature and rest-of-file guards; the benchmark review explicitly checks for overfit diffs |
| Fewer cards reach "passed" at first | Expected: the engine reports honestly instead of passing weak evidence. Track the calibration rate and improve the prompt |
| The junction shares the host `.venv` | `UV_NO_SYNC` and `UV_FROZEN`, explicit junction removal, and a test |
| Orphaned processes on Windows | Kill the whole process tree on timeout |
| Slow repo test suites | Configurable timeout; `unavailable` blocks auto-commit instead of passing silently |
| Prompt drift between code and the cloud agents | Run the update script when prompts change. Optionally, at startup, compare the cloud agent's instructions with the code and log a warning on mismatch |
| Extra cost | Calibration adds a few seconds of pytest and the Codestral prompt gets longer. This is outweighed by removing Vibe agent #2 (up to 500 s per attempt) |
| Merge interplay with the Route A work in progress | Resolve in Phase 0 (2 small conflicts). Route A behaviour is unchanged by this plan |

---

## 11. Open decisions

| ID | Decision | Options | Recommendation |
|---|---|---|---|
| D1 | How much of the file may a fix change | (a) only the target function body (current guard); (b) also helpers the target calls in the same file, listed in the proposal | Start with (a); add (b) if the benchmark shows real fixes being rejected |
| D2 | May `contract_tested` be committed by hand | Yes with a warning, or never | Yes, with a warning and the level recorded in the PR |
| D3 | Commit generated tests into the target repo's PR | Yes or no | Later. It needs async test support in the target repo and agreement from that repo's owners |
| D4 | Long-term test source | Keep both Codestral tests and scenario tests, or Codestral only (possibly a dedicated test-writing agent; upstream already reserves `CODESTRAL_TEST_AGENT_ID`) | Keep both until the benchmark shows which source calibrates more often |
| D5 | When to delete the legacy engine | Fixed date after go-live | 2 weeks after go-live, if no fallback was needed |

---

## Appendix A: Evidence gathered on 2026-10-28

| Item | Finding |
|---|---|
| Windows symlink | `os.symlink` failed with `WinError 1314` (privilege not held) on the development machine |
| Environment build in a sandbox copy of `trial-workflow` (`uv run pytest --version`) | 42 s with a cold cache (downloaded `mistralai`, `temporalio`, `mypy`; installed 97 packages); 10 s with a warm cache. `uv.lock` unchanged |
| `trial-workflow` test setup | `.venv` has pytest 9.1.1 from the `dev` dependency group. `test/judge_mini_stress_test.py` has 0 collectable tests. The one real test, `test_ecommerce_claims.py`, is at the repo root and is `async` |
| Upstream regression discovery on `trial-workflow` | Selects `test/` (0 tests), so the gate checks nothing |
| Plugin registration in upstream | No `-p`, `conftest.py` or `PYTEST_PLUGINS`, so `_autofix_plugin.py` never loads |
| `pytest_test_code` plumbing in upstream | Produced by `fix_agent_service.propose_fix`; absent from `schemas/gitops.py`, `routes/gitops.py`, `GitOpsService.verify_autofix` and `frontend-3` |
| Merge dry run (local uncommitted work onto `origin/himanshu-v2`) | 2 conflicts in `gitops_service._propose_agent_fix`; untracked `frontend-3/package-lock.json` collides with an upstream file |
| Backend Python | 3.13.5 (`requires-python >= 3.10`) |

## Appendix B: Glossary

| Term | Meaning |
|---|---|
| Calibration | Running the generated tests on the unpatched code to check that each test behaves as its role requires |
| Repro test | A test that must **fail** on the unpatched code, for a valid reason, and **pass** after the fix |
| Happy-path / edge test | Characterization tests that must pass both before and after the fix, to show nothing else broke |
| Valid failure reason | An assertion failure, or the exception type seen in the trace. Not an import, signature, fixture or network error |
| Verification level | The strength of evidence for a result (§6.2). It decides auto-commit |
| Sandbox | A temporary copy of the target repo where Vibe may edit; the real repo is touched only by copy-back or commit |
| Junction | A Windows directory link (`mklink /J`) that needs no admin rights; used to share the target repo's `.venv` with the sandbox |
