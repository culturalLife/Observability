# Backend Code Review — 2026-09-30

**Scope:** the whole backend under `backend/` (branch `himanshu-v2`, commit `a8e2fc6`).

**Coverage:** core, API routes, integrations, schemas, repositories, the telemetry and evaluation services, and the autofix services were read end to end. The three largest analysis modules (`token_agent_service.py`, `trace_eval_service.py`, `cluster_worker.py`) got a structural pass and targeted reads only.

**How it was checked:**
- Ruff lint over `app/`.
- A full app import.
- Route probes with FastAPI `TestClient`.
- The test suite: 46/46 pass. The tests only cover 4 service modules; no route is tested.

**Severity legend:** 🔴 Critical · 🟠 Bug · 🟡 Design/Config · 🧹 Cleanup · 📝 Docs/Comments

---

## Part 1 — Task List (overview)

Tick items off as they are done. Each ID links to its detailed entry in Part 2.

### 🔴 P0 — Security & data safety (do first)

- [ ] **S1** — Rotate every key committed in `backend/.env` (GitHub PAT/token, Mistral, Groq, NVIDIA). Untrack the file and purge it from git history.
- [ ] **S2** — Add authentication to the API. Right now it is fully open.
- [ ] **S3** — Stop running Vibe CLI (`--trust --auto-approve`) on request-supplied `custom_repo_path`, `root_cause` and `actionable_fix`. This is remote code execution.
- [ ] **S4** — Never send the server's env API key to a request-supplied `base_url` (`/judges/providers/test`, `/judges/{id}/eval`).
- [ ] **S5** — Remove the HTTP endpoints that write API keys into `backend/.env` (`/judges/credentials`, `POST /judges` with `api_key`).
- [ ] **S6** — Enforce that paths stay inside the repo in `local_code_reader.read_file` and in the LLM file tools.
- [ ] **S7** — Enforce that paths stay inside the repo in `apply_fix`. It can currently read any server file and push it to GitHub.
- [ ] **S8** — Make `propose-fix` (Route A) read-only. It currently calls `beta.agents.update()` on the live agent.
- [ ] **S9** — Make `apply_fix` commit only the approved patch. It currently commits the whole local file and has destructive append/replace fallbacks.

### 🟠 P1 — Confirmed bugs

- [ ] **B1** — `GET /api/judges?type_filter|model_filter|provider_filter=…` returns 500 (`List` is not imported).
- [ ] **B2** — `GET /api/autofix/history?source=…` returns 500 (`Optional` is not imported).
- [ ] **B3** — `GET /openapi.json` returns 500, so the Swagger `/docs` page is broken (same cause as B1/B2).
- [ ] **B4** — `GET /api/clusters/macro` returns 404 because the `/{cluster_id}` route shadows it.
- [ ] **B5** — The token detector cache is keyed by `id(list)`. It rarely hits and can return another request's findings.
- [ ] **B6** — `PATCH /agents/{id}` silently drops `temperature`.
- [ ] **B7** — The workflows `page_size` parameter is ignored.
- [ ] **B8** — The traces `service_name` filter matches the root span name, not the service name.
- [ ] **B9** — `/tokens/findings/{id}` skips the time-window filter that `/tokens/findings` applies.
- [ ] **B10** — The overview route raises `HTTPException(204)` with a body.
- [ ] **B11** — An f-string with a backslash needs Python 3.12+, but the project declares `>=3.10`.
- [ ] **B12** — `async def` routes run blocking I/O, LLM and Spark calls and freeze the event loop.
- [ ] **B13** — The global Vibe lock can be held for tens of minutes, which serialises all verifications.
- [ ] **B14** — The Vibe output parser reports a false PASS when no JSON is returned.
- [ ] **B15** — `AgentConversationVerifier` verifies a clone of an agent that `propose` has already patched.

### 🟡 P2 — Fabricated data, config & architecture

- [ ] **D1** — Stop fabricating event content and default models in `events.py`.
- [ ] **D2** — Stop estimating `nb_activities`/`nb_errors` and synthesising fake workflow graphs, statuses and timestamps.
- [ ] **D3** — Flag the hardcoded latency baselines as fallbacks, and don't trigger Spark from inside an evaluation.
- [ ] **D4** — Remove the personal defaults: `C:/Users/Himanshu/...`, `culturalLife/fixAgentTesting`, and the hardcoded JDK path.
- [ ] **D5** — Fix the `OVERVIEW_CACHE_TTL_S` default: 60000 s in code vs 60 in `.env.example`.
- [ ] **D6** — `load_dotenv(override=True)`: real environment variables should win.
- [ ] **D7** — `_clean()` truncates values at `#`, which breaks secrets that contain `#`.
- [ ] **D8** — Lifespan creates cloud agents and rewrites `.env` at startup, and its errors are mislabelled as Spark errors.
- [ ] **D9** — Agent system prompts are applied only when an agent is created; later prompt edits never propagate.
- [ ] **D10** — Merge the duplicate raw-trace caches (overview and trace service) and stop importing the private `_fetch_raw_traces`.
- [ ] **D11** — Add locking and atomic writes to `custom_judge_storage`.
- [ ] **D12** — Sync `requirements.txt` with `pyproject.toml`, and add pytest as a dev dependency.
- [ ] **D13** — Reconsider PySpark: it runs a 2 GB JVM to aggregate ≤500 rows.
- [ ] **D14** — Stop copying the server's `MISTRAL_API_KEY` into the sandbox `.env` of the target repo.

### 🧹 P3 — Dead code & redundancy

- [x] **C1** — Remove unused functions, classes, exceptions and env vars (full list in Part 2).
- [x] **C2** — Remove, or keep deliberately, the endpoints the frontend never calls. *(`POST /gitops/batch-run-pipeline` kept deliberately.)*
- [x] **C3** — Remove dead assignments and unreachable branches.
- [x] **C4** — Deduplicate `_obj_to_dict` (6 copies), the "404"-string mapping (~20 copies) and the LLM JSON extraction (~6 copies).
- [x] **C5** — Deduplicate the agent tool-call loop, batch chunking and the verification-evidence markdown.
- [x] **C6** — Move the test-harness validator into a real `.py` module instead of a manually synced string copy.
- [x] **C7** — Fix the ~180 ruff issues (unused imports, undefined type names in `cluster_service.py`).
- [x] **C8** — Move UI presentation data (CSS colours) out of `judge_service`.

### 📝 P4 — Docs, comments & repo hygiene

- [x] **M1** — Fix the ~15 module docstrings and `_origin` strings that still name pre-refactor paths.
- [x] **M2** — Fix docstrings that contradict the code (list in Part 2).
- [x] **M3** — Remove machine- and project-specific text from the Vibe prompts.
- [x] **M4** — Delete `backend/scripts/` (52 ad-hoc scripts), or convert the useful ones into real tests. *(5 judge provisioning scripts kept; the rest removed.)*
- [x] **M5** — Untrack `backend/data/cluster_cache.json` (runtime cache with real trace data) and anchor its path. *(Still present in git history.)*
- [x] **M6** — Add route-level tests; they would have caught B1–B4.

---

## Part 2 — Detailed Findings

All paths are relative to the repository root.

### 🔴 Security & data safety

#### S1 — Secrets committed to git
- **Where:** `backend/.env`. The file is tracked and appears in 6 commits (the first is `171be0a`).
- **Problem:** it contains a real GitHub PAT/token and Mistral, Groq and NVIDIA API keys.
- **Fix:**
  1. Rotate every key.
  2. Run `git rm --cached backend/.env`.
  3. Add `.env` to `.gitignore`.
  4. Purge the file from history (`git filter-repo`).
  5. Keep only `.env.example` in the repo.

#### S2 — No authentication
- **Problem:** every route is unauthenticated. CORS is not access control.
- **Fix:** add an API key or OAuth dependency on `api_router`, at minimum for the gitops, judges/credentials, agents PATCH and autofix routes.

#### S3 — Remote code execution via Vibe verification
- **Where:** `backend/app/services/autofix/vibe_verification_service.py` L1298 and L1521-1529; routes `/gitops/verify-fix` and `/gitops/verify-fix-stream`.
- **Problem:** `custom_repo_path` comes from the request and selects the working directory. `root_cause` and `actionable_fix` are pasted into the prompt of an agent that runs with `--trust --auto-approve` and has bash access. A request can make the server run arbitrary commands.
- **Fix:**
  - Drop `custom_repo_path` from the API.
  - Allow only configured repositories.
  - Treat telemetry and request text as untrusted.
  - Run Vibe in an isolated container.

#### S4 — Server API keys sent to attacker-chosen URLs
- **Where:** `backend/app/catalog/llm_providers.py` L145-186 (`test_and_fetch_provider_models`); `backend/app/services/evaluation/multi_provider_eval_service.py` L104.
- **Problem:** if `base_url` is supplied without `api_key`, `get_resolved_credentials` falls back to the env key and sends it as `Authorization: Bearer …` to that URL.
- **Fix:** use the env key only with the provider's default or env-configured base URL. A custom `base_url` must come with a caller-supplied key.

#### S5 — API keys persisted over HTTP
- **Where:** `backend/app/catalog/llm_providers.py` L313 (`save_provider_credentials` → `_persist_env_file`); routes `POST /judges/credentials` and `POST /judges`.
- **Problem:** anyone can overwrite any provider key in `backend/.env` and in `os.environ`.
- **Fix:** remove these endpoints, or put them behind admin auth and a proper secret store.

#### S6 — Arbitrary file read / path traversal
- **Where:** `backend/app/services/autofix/local_code_reader.py` L38-46 (`read_file`); also `extract_callable_metadata`, `read_file_with_context` and `list_python_files`.
- **Problem:** `root / file_path` with `../` or an absolute path escapes the repo. The LLM tool `read_codebase_file` uses this function, so a prompt injection in trace data can read `backend/.env`.
- **Fix:** resolve the path, then require `resolved.is_relative_to(root)`; otherwise raise.

#### S7 — `apply_fix` can publish arbitrary server files to GitHub
- **Where:** `backend/app/services/autofix/fix_agent_service.py` L405-411.
- **Problem:** `Path(LOCAL_REPO_PATH) / target_file` uses `target_file` from the request, and whatever is read gets committed.
- **Fix:** apply the same containment check as S6.

#### S8 — "Propose" mutates the production agent
- **Where:** `backend/app/services/autofix/gitops_service.py` L151-174.
- **Problem:** Phase 1 is documented as read-only and human-approved, but it calls `client.beta.agents.update()`. The fallbacks make it destructive:
  - L162-163: if `original_snippet` is not found, the entire instructions are replaced with `proposed_snippet`.
  - L166-170: if parsing the tools JSON fails, the snippet is written into `instructions`.
- **Fix:** return the proposal only, and move the update into an explicit apply step. Never replace the whole instructions on a failed match; fail instead.

#### S9 — `apply_fix` ignores the approved patch
- **Where:** `backend/app/services/autofix/fix_agent_service.py` L343-349 and L404-411.
- **Problem:**
  - If the local file exists, `full_content` is the whole local file, which verification has already overwritten by copying back from the sandbox. `code_fix.before/after` is ignored.
  - If `before` is not found, `after` is appended to the end of the file (L346-347). Otherwise the file may be replaced by the snippet (L349).
  - The `dev` and `main` branches are hardcoded, and the unused `get_default_branch` is ignored.
- **Fix:** commit only an explicit, reviewed diff. Fail when `before` doesn't match, and make the branches configurable.

### 🟠 Confirmed bugs

#### B1 / B2 / B3 — Missing typing imports break routes and OpenAPI
- **Where:** `backend/app/api/v1/routes/judges.py` L102-104 (`List`); `backend/app/api/v1/routes/autofix_history.py` L33 (`Optional`).
- **Problem:** with `from __future__ import annotations`, FastAPI can't resolve the forward refs.
  - Reproduced: `GET /api/judges?type_filter=A` → 500 (`PydanticUserError … not fully defined`).
  - Reproduced: `GET /api/autofix/history?source=x` → 500.
  - Reproduced: `GET /openapi.json` → 500, so `/docs` can't load the spec.
- **Also:** `backend/app/api/v1/routes/datasets.py` L155-156 (`Dict`) and `backend/app/integrations/mistral/observability.py` L40 (`Optional`) have the same missing imports. They are only harmless because the annotations are local or deferred.
- **Fix:** add the imports and enable ruff F821 in CI.

#### B4 — Route shadowing in clusters
- **Where:** `backend/app/api/v1/routes/clusters.py`. `GET /{cluster_id}` (L402) is registered before `GET /macro` (L580).
- **Problem:** reproduced: `GET /api/clusters/macro` → 404 `Cluster 'macro' not found`.
- **Fix:** register the literal paths first, or delete the legacy routes (see C2).

#### B5 — Detector cache keyed by `id()`
- **Where:** `backend/app/services/tokens/token_agent_service.py` L1561.
- **Problem:** `get_sampled_spans()` returns a fresh `list(...)` each call, so hits are rare. CPython reuses ids of freed lists, so a different span list (another window or limit) can get cached findings that aren't its own. The comment says "lock-free", but the code uses a lock.
- **Fix:** key on a content hash (for example the span IDs plus window and limit), or cache inside `spans_cache`.

#### B6 — `temperature` silently dropped
- **Where:** `backend/app/integrations/mistral/agents.py` L171-197.
- **Problem:** the parameter is accepted but never added to `merged`.

#### B7 — Workflow `page_size` ignored
- **Where:** `backend/app/integrations/mistral/workflows.py` L209-226.
- **Problem:** `list_runs(**kwargs)` is never passed `page_size`.

#### B8 — Wrong field for the `service_name` filter
- **Where:** `backend/app/services/telemetry/trace_service.py` L84-86.
- **Problem:** the filter checks `t["root"]` (the root span name).

#### B9 — Finding detail inconsistent with the list
- **Where:** `backend/app/api/v1/routes/tokens.py` L112-126.
- **Problem:** the detail route has no `filter_spans_by_window` and no error handling.

#### B10 — 204 with a body
- **Where:** `backend/app/api/v1/routes/overview.py` L55.
- **Fix:** return an empty payload with 200, or a plain 204 `Response`.

#### B11 — Python version mismatch
- **Where:** `backend/app/services/autofix/vibe_verification_service.py` L1074 (backslash inside an f-string expression); `backend/pyproject.toml` declares `requires-python >=3.10` and `pythonVersion = "3.10"`.
- **Fix:** bump the declared version to `>=3.12`, or rewrite that line.

#### B12 — Blocking work inside `async def`
- **Where:** tokens, traces, overview, logs, events, judges, datasets, campaigns and `clusters.bridge_cluster_to_autofix`.
- **Problem:** synchronous SDK, HTTP, LLM and Spark calls run on the event loop, so one slow request stalls the whole server.
- **Fix:** declare the routes with `def` (FastAPI runs them in a threadpool), or use `run_in_threadpool`.

#### B13 — Global Vibe lock held too long
- **Where:** `vibe_verification_service.py` L1550 (`_VIBE_SESSION_LOCK`).
- **Problem:** the lock covers up to 3 attempts × 2 agents × a 500 s timeout, so every other verification waits.

#### B14 — False-positive verdict
- **Where:** `vibe_verification_service.py` L1234-1236.
- **Problem:** with no JSON output, the run "passes" if no fail keywords appear.
- **Fix:** treat missing structured output as FAIL or UNVERIFIED.

#### B15 — Verification of an already-patched agent
- **Where:** `backend/app/services/autofix/agent_verification_service.py`, together with S8.
- **Problem:** the temp clone is created from the live config, which propose has already modified, so before and after are no longer comparable.

#### Other smaller bugs
- **Stderr always empty:** `stderr=subprocess.STDOUT` means `stderr` is always empty (`vibe_verification_service.py` L1567).
- **Check doesn't prove the patch applied:** the "patch applied" check uses `proc.returncode == 0`, which says nothing about whether the file changed.
- **Missing default-branch handling:** `create_pr_from_dev_to_main` has no fallback for repos whose default branch isn't `main`.
- **Only one page of agents searched:** `get_agent_by_name` reads a single page (`page_size=100`), so agents beyond it are duplicated at startup.
- **Traces unviewable outside the cache:** `get_trace` raises 404 for any trace outside the cached ~500, even though `fetch_spans_raw(trace_id)` would work.
- **Root span assumed:** `evaluate_trace_suite` treats `mapped_spans[0]` as the root span.
- **Unbounded cache:** `_d1_llm_cache` (`token_agent_service.py` L83) grows without limit and has no lock.

### 🟡 Fabricated data, config & architecture

#### D1 — Fabricated events
- **Where:** `backend/app/integrations/mistral/events.py` L54-64 and L188-195.
- **Problem:** it invents messages such as "Trace xxx query" and "Response for trace xxx", and defaults the model to `mistral-large-latest`. `fetch_event` returns made-up content when a trace has no spans.
- **Fix:** return empty or null fields, and mark `source` clearly.

#### D2 — Fabricated workflow metrics and graphs
- **Where:** `backend/app/integrations/mistral/workflows.py`.
- **Problem:**
  - L239: `nb_activities = duration/2500`.
  - L240: `nb_errors = 1` is a guess based on status.
  - `_flatten_span_tree` sets every span to `"ok"` and gives events fake `i*100` ms timestamps.
  - `_synth_graph_from_result` builds a fake agent graph.
- **Also:** `str(getattr(ex, "status"))` may produce `WorkflowExecutionStatus.FAILED`, which never matches `"FAILED"`. This needs verifying.
- **Stale docstring:** it says the layer raises `WorkflowError`; it actually returns `[]` or raises `MistralAPIError`.

#### D3 — Hidden latency defaults
- **Where:** `backend/app/services/telemetry/overview_service.py` L120-177.
- **Problem:** hardcoded p50/p95/p99 fallbacks are returned as if they were live data, and `get_overview` can trigger a full fetch plus Spark run from inside evaluation code.

#### D4 — Personal and hardcoded defaults
- **Where:**
  - `backend/app/core/config.py` L70: `DEFAULT_GITHUB_REPO` defaults to `culturalLife/fixAgentTesting`. The same fallback repeats in `fix_agent_service.py` L413 and L446 and `gitops_service.py` L39.
  - `config.py` L81: `LOCAL_REPO_PATH` defaults to `C:/Users/Himanshu/...`.
  - `backend/app/integrations/spark/session.py` L36-39: a hardcoded JDK path unconditionally overwrites `JAVA_HOME` and `PATH`.
  - The model names and base URL are hardcoded in several places: `mistral-medium-3-5` and `https://api.f418c72b5f65.dc.mistral.ai` (vibe L1536-1546).
- **Fix:** no personal defaults; fail fast if a required value is missing.

#### D5 — Wrong cache TTL default
- **Where:** `config.py` L62.
- **Problem:** the default is `60000` s (~17 h), `.env.example` says `60`, and the committed `.env` uses `6000`.

#### D6 — `.env` overrides the real environment
- **Where:** `config.py` L22 (`load_dotenv(..., override=True)`).
- **Problem:** in deployment, `.env` silently beats real environment variables.

#### D7 — `_clean()` truncates at `#`
- **Where:** `config.py` L36. The same logic is duplicated in `client.py` L47 and in vibe.
- **Problem:** any secret containing `#` is corrupted. python-dotenv already handles inline comments.

#### D8 — Startup side effects
- **Where:** `backend/app/core/lifespan.py` L38-51.
- **Problem:** `ensure_auto_fix_agents()` creates cloud agents and writes `.env` at startup, inside the same `try` as Spark, so its failures are logged as "SparkSession failed". `asyncio.get_event_loop()` is deprecated, and `SparkInitError` is imported but unused.

#### D9 — Agent prompt drift
- **Where:** `backend/app/services/autofix/codestral_service.py` L692-740 and L1090-1135.
- **Problem:** prompts and tools are set only on create, so edits to `*_SYSTEM_PROMPT` never reach existing agents.
- **Fix:** update the existing agent when its prompt or tools hash changes.

#### D10 — Duplicate caches
- **Where:** `overview_service._raw_traces` and `trace_service._raw_cache` both call `fetch_traces_raw(TRACE_PAGE_SIZE)`.
- **Problem:** the same data is fetched twice. `spans_cache.py` and `cluster_service.py` import the private `_fetch_raw_traces`, and there is no stampede protection.

#### D11 — Unsafe JSON storage
- **Where:** `backend/app/repositories/custom_judge_storage.py`.
- **Problem:** no lock and non-atomic `write_text`, so concurrent writes lose data. Compare `autofix_history_repository`, which does it correctly.

#### D12 — Dependency drift
- **Where:** `backend/requirements.txt` vs `backend/pyproject.toml`.
- **Problem:**
  - `requirements.txt` is missing groq, numpy, scikit-learn, torch, hdbscan and umap-learn.
  - It pins `mistralai==2.9.1` while pyproject says `>=1.0.0`.
  - pytest isn't declared anywhere, and the venv doesn't have it.
- **Fix:** keep one source of truth (uv), with a `[dependency-groups] dev = ["pytest", "ruff"]`.

#### D13 — PySpark overkill
- **Where:** `backend/app/integrations/spark/`.
- **Problem:** a local JVM with a 2 GB driver aggregates at most 500 traces (`MAX_TRACES`). pandas or plain Python would be simpler and faster.

#### D14 — Server key copied into the target repo
- **Where:** `vibe_verification_service.py` L268-293 (`_create_sandbox`).
- **Problem:** the server's `MISTRAL_API_KEY` is written into the sandbox `.env`, where an auto-approved agent with shell access can read it.

### 🧹 Dead code & redundancy

#### C1 — Unused symbols
| Symbol | Location |
|---|---|
| `GitOpsService.get_default_branch` | `services/autofix/gitops_service.py` L51 |
| `spans_cache.invalidate_cache` | `services/telemetry/spans_cache.py` L78 |
| `get_micro_clusters` (imported only) | `services/clustering/cluster_service.py` L482 |
| `JudgeAPIError`, `AgentAPIError`, `ConfigurationError`, `APIResponseError` | `core/exceptions.py` |
| `SpanClusterDetail` | `schemas/clusters.py` L209 |
| `ApplyGitOpsFixRequest` (comment falsely says the frontend uses it) | `schemas/gitops.py` L89-97 |
| `_SDKResponseValidationError` (comment says "must catch", never caught) | `integrations/mistral/campaigns.py` L27-34 |
| Env vars `MISTRAL_GITHUB_CONNECTOR_ID`, `MISTRAL_FIX_AGENT_ID` | `.env` / `.env.example` (never read) |
| `get_provider_info` import | `services/evaluation/judge_service.py` L20 |
| `_safe_live_log` import, `inspect` import | `services/autofix/vibe_verification_service.py` |

#### C2 — Endpoints the frontend never calls
- `GET /clusters/macro`, `/clusters/macro/{id}`, `/clusters/macro/{id}/spans`, `/clusters/micro/{m}/{id}/spans`, `/clusters/span/{id}`. Remove them together with `get_macro_*`, `get_spans_for_*`, `get_span_detail` and the legacy schemas.
- `POST /gitops/batch-run-pipeline`
- `GET /tokens/deep-dive/{id}` (alias)
- `GET /gitops/status`, a duplicate of `/gitops/agent-status` (the frontend uses both; consolidate).

#### C3 — Dead assignments and unreachable branches
- `vibe_verification_service.py` L1336-1355: `effective_inputs` is assigned, then overwritten at L1409.
- `clusters.py` L466-471: the `"unknown_component"` fallback can't be reached, because the f-string before it is always truthy.
- `clusters.py` L481-488: the `high_latency` branch and the `else` branch both set `CODE_LOGIC_FIX`.
- `cluster_service.py` L651-655: the `break` inside `as_completed` doesn't stop the fetches, because the pool's `with` block still waits for them all.
- `datasets.py` L63: `campaigns_data :=` walrus is a copy-paste leftover.
- `fix_agent_service.py` L466: an f-string with no placeholders.
- `trace_eval_service.py` L458-459 (`p95_ms`, `p99_ms`) and L784 (`j_type`), and `cluster_worker.py` L555 (`comps`): assigned, never used.

#### C4 — Duplicated helpers
- `_obj_to_dict` is copied into 6 modules: agents, campaigns, datasets, events, judges, observability. Move it to one shared util.
- The `"404" in str(exc) or "not found"` → NotFound mapping repeats about 20 times. Write one helper that uses the SDK's exception `status_code`.
- The "find `{`…`}` then `json.loads`" pattern repeats about 6 times across codestral, fix_agent and token services. Write one `parse_llm_json()`.

#### C5 — Duplicated flows
- The multi-turn tool loop exists twice: `CodestralCodebaseAgent.run` and `BatchCodestralAgent.synthesize_batch_scenarios`.
- Batch chunking is re-implemented inline in `routes/gitops.py` L349-351 instead of calling `batch_fix_service.chunk_file_groups`, which only the tests use.
- The verification-evidence markdown is built twice in `gitops_service.py` (L271-285 and L340-352), in different styles.
- `CodestralScenarioGenerationAgent` and `generate_synthetic_test_scenarios` are pass-through wrappers.
- `_build_vibe_prompt` is a pass-through wrapper.

#### C6 — Test harness generated as source strings
- **Where:** `vibe_verification_service.py` L307-974 and L1643+.
- **Problem:** a ~600-line harness is generated as an f-string, and `_validate_expected_outcome` / `_detect_domain_failure_dict` exist twice: as real functions and as a manually synced string.
- **Fix:** ship `harness_utils.py` and a harness template as real files and copy them into the sandbox.

#### C7 — Lint
- **Command:** `uvx ruff check app --select F,B`.
- **Result:** about 180 findings, including roughly 60 unused imports.
- **Undefined names:** `cluster_service.py` has about 60 F821 errors (`Any`, `Dict`, `List`, `Optional`, `Tuple` are never imported). It only works because of `from __future__ import annotations`.

#### C8 — Presentation data in the backend
- **Where:** `services/evaluation/judge_service.py` L319-432.
- **Problem:** `TOKEN_DETECTORS_METADATA` contains CSS colours (`var(--pop-pink)`, hex values). Move it to a catalog module, and move the colours to the frontend.

### 📝 Docs, comments & hygiene

#### M1 — Stale paths in module docstrings and `_origin` strings
These still name the pre-refactor locations:
- `event_service`, `log_service`, `overview_service`, `trace_service`, `workflow_service`, `spans_cache` → `app/services/…`, now under `telemetry/`.
- `judge_service`, `multi_provider_eval_service` → `app/services/…`, now under `evaluation/`.
- `gitops_service`, `fix_agent_service`, `codestral_service`, `local_code_reader`, `vibe_verification_service` → `app/services/…`, now under `autofix/`.
- `token_agent_service` → `app/services/…`, now under `tokens/`.
- `catalog/llm_providers.py` and `catalog/pricing.py` → `app/core/…`.
- `repositories/*.py` → `app/services/…`.

#### M2 — Docstrings that contradict the code
- `gitops_service.py` L6-8 says it uses the "Mistral Platform Fix Agent … GitHub MCP Connector"; it calls the GitHub REST API directly.
- `gitops.py` route docstring: "propose-fix (read-only)" (see S8). The endpoint list is also incomplete: it lacks verify, bulk and batch.
- `codestral_service.py` L295 says "powered by Codestral (`codestral-2508`)"; the model is `mistral-medium-latest` (L38).
- `token_agent_service.py` L16 says "All calculations are deterministic"; D1 calls an LLM classifier.
- `tokens.py` L134 says "all 5 token detectors"; there are 8.
- `token_agent_service.py` L1540 says "lock-free dict"; the code uses a lock.
- `spans_cache.py` L6 refers to `cost.py`, which doesn't exist.
- `config.py` L9-11 shows `settings.mistral_api_key`, but no `settings` object exists.
- `config.py` L89 says uv is used "only when repo has uv.lock and no .venv"; the code always prefers uv (`_detect_python_executable`). It also ignores `VERIFY_UV_PATH` and runs the literal `"uv"`.
- `app/main.py` L13-16 gives port 8000; the app runs on 8001.
- `events.py` route L7 says `/v1/observability/...`; the actual path is `/api/v1/observability/...`.
- `autofix_history_repository.py` L9 says "Stored at <backend_root>"; it actually stores at `data/`.
- `log_service.py` L11 says it generates synthetic logs, and `observability.py` L181 logs "Falling back to HTTP/synthetic logs"; neither exists.
- `.env.example` says "backendForTracing/ or fullApp/backend/… reads both locations", which is stale.
- The prompts hardcode "8-JUDGE EVALUATION SCORECARD" regardless of how many judges run.

#### M3 — Machine- and project-specific prompt text
- **Where:** `vibe_verification_service.py` L1000-1006.
- **Problem:** `C:/Users/Himanshu/...` and `tools/latency_tests/agent_handoff_scenarios.py = 63 KiB` appear inside a generic agent prompt, which also assumes Windows and Git Bash.

#### M4 — `backend/scripts/`
- **Problem:** 52 ad-hoc debug and `test_*` scripts, about 3,700 lines. Several hardcode `C:\Users\Himanshu` (`fix_vibe_config.py`, `update_vibe_config.py`, `create_runner.py`, `debug_raw_spans.py`, `test_vibe_direct.py`, `test_clean_vibe_run.py`). `pricing_extracted.txt` and `vibe_config.toml` are scratch artefacts.
- **Fix:** delete them, or promote the useful ones into `tests/`.

#### M5 — Committed runtime cache
- **Problem:** `backend/data/cluster_cache.json` (84 KB of real trace data) is committed, and its path is relative to the working directory (`cluster_service.py` L34). `CLUSTER_MAX_SPANS` is described as "spans / traces", but it caps spans.
- **Fix:** gitignore the file and anchor its path to `_BACKEND_DIR`.

#### M6 — Tests
- **Problem:** the 4 test files cover only the services. Add `TestClient` route tests with a mocked SDK; they would have caught B1–B4.
- **Also:** 7 unused imports in the tests, and a redefined `TokenFinding` in `test_token_agent_service.py` L358.

---

## Suggested order of work

1. **S1** — rotate keys and scrub git history. *(same day)*
2. **S2–S9** — auth, path containment, no request-controlled repo paths or base URLs, read-only propose, safe apply.
3. **B1–B4** — the quick 500/404 fixes, plus route tests (**M6**).
4. **B5–B15** — remaining bugs; switch blocking `async def` routes to `def`.
5. **D-items** — config defaults, fabricated data, cache consolidation, dependencies.
6. **C- and M-items** — cleanup, deduplication, docstrings, scripts folder.
