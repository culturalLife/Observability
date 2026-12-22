# 📚 Architecture & Engineering Q&A Reference (FAQ)

> **Document Purpose**: Centralized, definitive reference for architectural and implementation questions regarding Trace Metadata, Mistral Cloud Agents API, Workflow Activities, GitOps Auto-Fix mechanics, and Dual-Track Remediation.

---

## 📑 Table of Contents
1. [Q1: What happens when the user clicks "Propose Code Fix (Mistral Agent)"?](#q1-what-happens-when-the-user-clicks-propose-code-fix-mistral-agent)
2. [Q2: How do we know from traces whether a change is needed in an Activity, an Agent Config, or Local Python Code?](#q2-how-do-we-know-from-traces-whether-a-change-is-needed-in-an-activity-an-agent-config-or-local-python-code)
3. [Q3: What endpoints and capabilities exist on the Mistral Cloud Agents API?](#q3-what-endpoints-and-capabilities-exist-on-the-mistral-cloud-agents-api)
4. [Q4: How does Dual-Track / Dual-Update work for Agents (Cloud vs Local Repo)?](#q4-how-does-dual-track--dual-update-work-for-agents-cloud-vs-local-repo)
5. [Q5: How are Python Workflow Activities remediated via GitOps?](#q5-how-are-python-workflow-activities-remediated-via-gitops)
6. [Q6: What is the fallback mechanism if the Fix Agent or GitHub Connector encounters an error?](#q6-what-is-the-fallback-mechanism-if-the-fix-agent-or-github-connector-encounters-an-error)

---

## Q1: What happens when the user clicks "Propose Code Fix (Mistral Agent)"?

**Outcome**: The system initiates **Phase 1 (Read-Only Analysis)** of the Human-In-The-Loop (HITL) GitOps pipeline. The Mistral Platform Fix Agent inspects the target repository via the GitHub MCP connector, diagnoses the failure against judge verdicts, and generates a structured surgical code patch for human review without modifying the repository.

### Step-by-Step Execution Flow
1. **Frontend Trigger** ([`frontend/src/routes/evaluations.tsx`](file:///frontend/src/routes/evaluations.tsx)):
   - `handleProposeGitOpsFix(card, idx)` sets card state to `proposing: true` (displaying `"Mistral Agent Reading Repo & Analyzing..."`).
   - Dispatches `POST /api/gitops/propose-fix` with:
     - `trace_id` (or `execution_id`)
     - `failing_component` (e.g. `VerificationToolAgent`, `check_warehouse_inventory`)
     - `anomaly_category` (e.g. `TOOL_INVALID_ARGUMENTS`, `STATE_DROPPED`)
     - `eval_summary` (verdicts from all 6 active judges)
     - `prerequisites` (failing span ID, diagnosis, initial patch proposal, confidence score, preventative measures).
2. **Backend Routing & Provisioning** ([`backend/app/api/v1/routes/gitops.py`](file:///backend/app/api/v1/routes/gitops.py) & [`backend/app/services/gitops_service.py`](file:///backend/app/services/gitops_service.py)):
   - `propose_gitops_fix()` invokes `GitOpsService.propose_autofix()`.
   - Calls `ensure_fix_agent()` in [`fix_agent_service.py`](file:///backend/app/services/fix_agent_service.py) which checks for `MISTRAL_FIX_AGENT_ID` or creates a persistent `mistral-medium-latest` agent with the GitHub MCP Connector attached.
3. **Agent Read-Only GitHub Analysis** ([`backend/app/services/fix_agent_service.py`](file:///backend/app/services/fix_agent_service.py)):
   - A conversation is started with the Fix Agent (`client.beta.conversations.start`).
   - The Fix Agent autonomously calls the GitHub MCP tool `get_file_contents` to fetch the source file from GitHub.
   - The agent analyzes the code against the multi-judge evaluation verdicts and generates a surgical `before`/`after` code patch formatted as structured JSON.
   - **Crucially, Phase 1 is strictly read-only: no branches, commits, or PRs are created on GitHub.**
4. **Human-In-The-Loop UI Rendering**:
   - The frontend receives the `ApiProposeFixResponse` and renders the **"Mistral Fix Agent Proposal Ready for Review"** banner.
   - Displays confidence score, target file path, proposed PR title, agent diagnosis, and a verbatim side-by-side diff preview (`- BEFORE` vs `+ AFTER`).
   - Presents the **`[Approve & Open PR]`** button for human sign-off.

---

## Q2: How do we know from traces whether a change is needed in an Activity, an Agent Config, or Local Python Code?

**Outcome**: OpenTelemetry span attributes and operation names distinguish whether a failure occurred in a **Workflow Activity** (local code), a **Mistral Cloud Agent** (hosted config), or a **Tool Function**.


### Telemetry Attribute Mapping Matrix

| Component Type | Identifying Span Attributes & Operations | Where Configuration/Code Lives | Remediation Route |
|:---|:---|:---|:---|
| **Mistral Cloud Agent** | `mistral.agent.id` (`ag_...`), `gen_ai.agent.id`, `gen_ai.agent.name`, `operation_name = "invoke_agent"` | Mistral Cloud Platform (`https://api.mistral.ai/v1/agents`) | `PATCH /api/agents/{agent_id}` (Direct API) + Optional Local Sync |
| **Workflow Activity** | `gen_ai.activity.name`, `gen_ai.activity.status`, `gen_ai.activity.result`, `operation_name = "execute_activity"` | Local Python codebase (e.g. `activities.py`, `workflows/steps.py`) | GitOps PR (Branch + Commit + PR) |
| **Tool / Function Call** | `gen_ai.tool.name`, `gen_ai.tool.call.arguments`, `gen_ai.tool.result`, `operation_name = "execute_tool"` | Local codebase tool functions or Cloud MCP Connectors | GitOps PR or Agent Tool Schema update |
| **Workflow Orchestrator** | `gen_ai.workflow.name`, `gen_ai.workflow.execution_id`, `document.id`, `claim.id` | Local workflow orchestration code | GitOps PR |

### Code Implementation
1. **Prerequisite Extraction** ([`trace_eval_service.py:80-149`](file:///backend/app/services/trace_eval_service.py#L80-L149)):
   - Traverses all spans for an execution unit.
   - Extracts `mistral.agent.id` / `gen_ai.agent.id` into `discovered_agents`.
   - Extracts `gen_ai.activity.name` into `agent_handoff_steps`.
   - Extracts `gen_ai.tool.name` into `tool_calls`.
   - Extracts `exception.message` and `exception.stacktrace` into `failure_details`.
2. **Dual-Track Classification** ([`trace_eval_service.py:353-361`](file:///backend/app/services/trace_eval_service.py#L353-L361)):
   - If the failing component matches an agent ID starting with `ag_...` in `discovered_agents` or `list_agents()`, `target_agent_id` is set to the `ag_...` ID (**Mistral Cloud Agent**).
   - If no `ag_...` ID matches, `target_agent_id` is set to `None` (**Python Code Component / Activity**).
   - The UI uses `target_agent_id` to render `[Update Agent (Mistral API)]` for Cloud Agents and `[Propose Code Fix]` for Python code activities.

---

## Q3: What endpoints and capabilities exist on the Mistral Cloud Agents API?

**Outcome**: The Mistral Beta Agents API (`https://docs.mistral.ai/api/endpoint/beta/agents`) provides complete CRUD and versioning capabilities over hosted agents, including instructions, tools, handoffs, hyperparameters, and guardrails.

### SDK Method Signatures (`mistralai.client.beta.agents`)

```python
# 1. Update live agent configuration
client.beta.agents.update(
    agent_id="ag_019f...",
    name="Updated Agent Name",
    description="Updated agent description",
    instructions="Updated system instructions / prompt",  # System prompt
    tools=[...],                                          # Function tools, connectors, code interpreter, web search
    handoffs=["ag_target_1", "ag_target_2"],              # Target agents for multi-agent delegation
    completion_args={                                     # Hyperparameters
        "temperature": 0.2,
        "top_p": 0.95,
        "max_tokens": 4096
    },
    guardrails=[...],                                     # Safety guardrail configs
    model="mistral-medium-latest",                        # Model selection
    version_message="Auto-remediated via Mistral Observability Judge Verdicts"
)
```

### Full Endpoint Coverage

| API Endpoint | SDK Method | Purpose |
|:---|:---|:---|
| `GET /v1/agents` | `client.beta.agents.list(page_size=...)` | Lists all agents in workspace |
| `POST /v1/agents` | `client.beta.agents.create(...)` | Provisions a new platform agent |
| `GET /v1/agents/{agent_id}` | `client.beta.agents.get(agent_id=...)` | Fetches live prompt, tools, model, and handoffs |
| `PATCH /v1/agents/{agent_id}` | `client.beta.agents.update(agent_id=..., ...)` | Updates agent configuration and creates a new version |
| `DELETE /v1/agents/{agent_id}` | `client.beta.agents.delete(agent_id=...)` | Deletes an agent |
| `GET /v1/agents/{agent_id}/versions` | `client.beta.agents.list_versions(...)` | Lists version history for auditing/rollback |
| `POST /v1/agents/{agent_id}/aliases` | `client.beta.agents.create_version_alias(...)` | Pins aliases (e.g. `prod`, `staging`) to specific versions |

---

## Q4: How does Dual-Track / Dual-Update work for Agents (Cloud vs Local Repo)?

**Outcome**: When an agent failure occurs, the agent's primary configuration is updated on Mistral Cloud via the API. If the repository also contains local prompt/schema files, a simultaneous GitOps PR is created to keep local code in sync.

### Dual-Update Architecture

```
                               ┌────────────────────────────────┐
                               │  Remediation Trigger for Agent │
                               │     (e.g., Intake Agent)       │
                               └───────────────┬────────────────┘
                                               │
                       ┌───────────────────────┴───────────────────────┐
                       ▼                                               ▼
        Track 1: Cloud API Update                       Track 2: Local Repo Sync
  ┌─────────────────────────────────────────┐     ┌─────────────────────────────────────────┐
  │ PATCH /api/agents/{agent_id}            │     │ GitOps Auto-Fix Pipeline                │
  │ • Updates instructions on Mistral Cloud │     │ • Locates prompt file in repository     │
  │ • Updates tools, handoffs, temperature  │     │ • Synthesizes surgical replacement      │
  │ • Creates versioned release snapshot    │     │ • Opens GitHub Pull Request for review  │
  └─────────────────────────────────────────┘     └─────────────────────────────────────────┘
```

1. **Cloud Update (Live)**: Updates the active agent running on Mistral Cloud without requiring redeployment.
2. **Repository Sync (Version Control)**: Ensures that infrastructure-as-code or prompt definitions in git do not drift from the cloud state.

---

## Q5: How are Python Workflow Activities remediated via GitOps?

**Outcome**: Activities (e.g. `activities.py`) exist exclusively as application source code in the repository. They are remediated by fetching the file, generating surgical diffs via Codestral / Fix Agent, and raising a Pull Request.

### Workflow Activity Remediation Lifecycle
1. **Detection**: `trace_eval_service` flags an error or quality failure on a span with `gen_ai.activity.name` (with no `ag_...` agent ID).
2. **File Resolution**: Resolves the target file in the GitHub repository (e.g. `backend/app/workflows/activities.py`).
3. **Phase 1 — Proposal**:
   - Fix Agent reads the file using the GitHub MCP tool `get_file_contents`.
   - Generates exact `before` snippet (verbatim substring) and `after` replacement.
   - Human developer reviews proposal on the `/evaluations` dashboard.
4. **Phase 2 — Apply**:
   - On clicking **`[Approve & Open PR]`**, a new branch (`autofix/{component}-{short_id}`) is created, the patched file is committed, and a Pull Request is opened with the evaluation diagnosis in the PR description.

---

## Q6: What is the fallback mechanism if the Fix Agent or GitHub Connector encounters an error?

**Outcome**: The system implements multi-layered deterministic fallbacks so that neither agent hallucination nor connector timeouts disrupt the auto-fix pipeline.

1. **Phase 1 Synthesis Fallback**:
   - If the Fix Agent does not return a verbatim matching `before` snippet, the backend fetches the file directly via GitHub REST API and invokes `synthesize_code_patch()` via `codestral-latest` ([`codestral_service.py:191-279`](file:///backend/app/services/codestral_service.py#L191-L279)).
2. **Phase 2 PR Creation Fallback**:
   - If the Fix Agent fails to execute the GitHub MCP write tools, `_apply_fix_via_github_api()` in [`fix_agent_service.py:313-410`](file:///backend/app/services/fix_agent_service.py#L313-L410) takes over and creates the branch, commits the file, and publishes the Pull Request directly via GitHub REST API using `GITHUB_PAT`.

---

## Q7: How does Phase 2.5 Local Sandbox Verification work?

**Outcome**: When the user clicks **`[🧪 Run Local Verification]`** on a proposed fix card:
1. **Isolated Sandbox**: `VerificationService` creates an ephemeral directory in `backend/scratch/sandboxes/sandbox_<id>`.
2. **Context Preservation**: Copies source files, test folders, configuration (`pyproject.toml`, `uv.lock`), and `.env` into the sandbox.
3. **Surgical Patch Injection**: Injects the proposed `before` $\rightarrow$ `after` code modification only into the sandbox target file.
4. **Three-Level Automated Checks**:
   - **Level 0 (Syntax AST)**: Runs Python `ast.parse()` to guarantee syntax and indentation integrity (<5ms).
   - **Level 1 (Bytecode & Static Analysis)**: Runs `py_compile.compile()` to verify semantic correctness and symbol tables (<10ms).
   - **Level 2 (Isolated Test Execution)**: Runs the targeted test suite or module verification (`python test/...` or `pytest`) and captures exit code, execution time, stdout, and stderr.
5. **Zero Git Pollution / Clean Teardown**: The sandbox is completely deleted in a `try ... finally` block. Your active workspace and open IDE files are never touched or modified.
6. **PR Evidence**: When the PR is published, the exact verification logs and timestamps are embedded into the GitHub Pull Request description.

---

## Q8: How does Verification work for Mistral Platform Agents vs Python Workflow Activities?

**Outcome**: The verification engine detects whether a failing component is a Python workflow activity (`activities.py`) or a Mistral Platform Agent (`target_agent_id` starting with `ag_...`) and automatically routes to the appropriate verification engine:

```
                       ┌──────────────────────────────────────────────┐
                       │           Incoming Fix Verification          │
                       └──────────────────────┬───────────────────────┘
                                              │
                                   Has target_agent_id?
                                      /              \
                                    YES               NO
                                    /                  \
    ┌──────────────────────────────────────┐    ┌──────────────────────────────────────┐
    │      AgentConversationVerifier       │    │     VerificationService (Sandbox)    │
    ├──────────────────────────────────────┤    ├──────────────────────────────────────┤
    │ 1. Fetches live config from Cloud    │    │ 1. Copies local repo to ephemeral dir│
    │ 2. Applies patch to instructions/tool│    │ 2. Auto-detects toolchain (.venv/uv) │
    │ 3. Creates temp clone agent [VERIFY] │    │ 3. Injects patch into file copy      │
    │ 4. Executes 3 synthetic live turns   │    │ 4. Runs AST syntax & py_compile      │
    │ 5. Asserts refusal/output schemas    │    │ 5. Runs callable boundary activity   │
    │ 6. Deletes temp agent (finally)      │    │ 6. Cleans up sandbox directory       │
    └──────────────────────────────────────┘    └──────────────────────────────────────┘
```

| Aspect | Python Workflow Activity | Mistral Platform Agent |
|:---|:---|:---|
| **Target Code** | Python `.py` file on local disk / GitHub | Instructions, Tools, Handoff rules on Mistral Cloud |
| **Execution Target** | Unwrapped async activity `fn(**inputs)` | `client.beta.conversations.start(agent_id=..., inputs=...)` |
| **Environment** | Developer's local `.venv` or `uv run` | Mistral Cloud Serverless Runtime |
| **Isolation / Sandboxing** | Ephemeral file copy in `scratch/sandboxes/` | Ephemeral clone agent `[TEMP-VERIFY] <name>` auto-deleted in `finally` |
| **Verification Output** | AST, Bytecode, per-input-set activity return values | Config validity, 3 live conversational turn results with response assertions |
