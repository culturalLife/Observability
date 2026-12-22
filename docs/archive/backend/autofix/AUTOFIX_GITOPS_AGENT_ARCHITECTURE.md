# 🤖 Auto-Fix GitOps Remediation Agent: Architecture & Specification

## 1. Overview & Objective
The **Auto-Fix GitOps Agent** is an autonomous self-healing subsystem for the Mistral Observability ecosystem. It bridges the gap between observability evaluations and repository codebases:

1. **Observability & Evaluation**: Consumes multi-agent telemetry and 6-judge evaluation verdicts from the Evaluation Service.
2. **Repository & Code Discovery**: Connects to the GitHub repository defined in `.env` (`DEFAULT_GITHUB_REPO`), locates the exact code file defining the failing component/agent.
3. **In-Context Fix Synthesis**: Feeds the real repository source code together with judge failure diagnoses into `codestral-latest` to generate verbatim `before` and `after` code replacements.
4. **Autonomous GitOps / Pull Request**: Creates an isolated branch on GitHub, applies the surgical patch, commits the fix, and opens a rich Human-In-The-Loop (HITL) Pull Request with audit details.

---

## 2. End-to-End Pipeline Architecture

```mermaid
sequenceDiagram
    autonumber
    participant UI as Observability Console (Frontend)
    participant Eval as Evaluation Service (trace_eval_service)
    participant Judges as 8 Mistral Judges (mistral-medium-latest / mistral-large-latest)
    participant CodeEngine as Codestral Engine (codestral-latest)
    participant GitOps as GitOps Service (gitops_service)
    participant GitHub as GitHub API / Repo (.env)

    UI->>Eval: POST /api/evaluations/batch (Scan traces)
    Eval->>Judges: Evaluate 8 Judges against workflow telemetry
    Judges-->>Eval: Return verdicts, scores & failure diagnostics
    Eval->>Eval: Detect Anomaly (Goal fail, schema error, handoff drop)

    rect rgb(30, 45, 60)
        Note over GitOps,GitHub: Auto-Fix Agent Workflow
        Eval->>GitOps: Resolve repository target (DEFAULT_GITHUB_REPO from .env)
        GitOps->>GitHub: GET /search/code & repo file tree
        GitHub-->>GitOps: Locate target source file (e.g., src/workflows/claims.py)
        GitOps->>GitHub: GET /repos/{owner}/{repo}/contents/{path} (Fetch raw code + SHA)
        GitHub-->>GitOps: Return current file contents & blob SHA

        GitOps->>CodeEngine: Synthesize fix using real file code + Judge suggestions
        CodeEngine-->>GitOps: Return exact code_fix {before, after, apply_target, description}

        GitOps->>GitOps: Apply surgical code replacement
        GitOps->>GitHub: POST /git/refs (Create branch autofix/{component}-{trace}-{ts})
        GitOps->>GitHub: PUT /contents/{path} (Commit patched file)
        GitOps->>GitHub: POST /pulls (Open Pull Request with Markdown Audit)
        GitHub-->>GitOps: Return PR URL & PR Number
    end

    GitOps-->>UI: Return PR link, diff summary, and remediation status
```

---

## 3. Core Subsystems & File Map

| Component | Path | Key Role |
| :--- | :--- | :--- |
| **Config & Env** | [config.py](file:///c:/Users/Himanshu/Downloads/mistralObservability/backendForTracing/fullApp/backend/app/core/config.py) | Loads `DEFAULT_GITHUB_REPO`, `GITHUB_PAT`, and `MISTRAL_GITHUB_CONNECTOR_ID`. |
| **GitOps Service** | [gitops_service.py](file:///c:/Users/Himanshu/Downloads/mistralObservability/backendForTracing/fullApp/backend/app/services/gitops_service.py) | Handles GitHub REST operations, code search, patching, branch creation, and PR publishing. |
| **Codestral Engine** | [codestral_service.py](file:///c:/Users/Himanshu/Downloads/mistralObservability/backendForTracing/fullApp/backend/app/services/codestral_service.py) | Prompts `codestral-latest` to synthesize structured remediation and code replacements. |
| **Evaluation Service** | [trace_eval_service.py](file:///c:/Users/Himanshu/Downloads/mistralObservability/backendForTracing/fullApp/backend/app/services/trace_eval_service.py) | Runs 8 workspace judges across telemetry to extract root causes and actionable suggestions. |
| **API Endpoints** | [gitops.py (Route)](file:///c:/Users/Himanshu/Downloads/mistralObservability/backendForTracing/fullApp/backend/app/api/v1/routes/gitops.py) | Exposes `POST /api/v1/gitops/apply-fix` and `GET /api/v1/gitops/status`. |
| **Frontend Console** | [evaluations.tsx](file:///c:/Users/Himanshu/Downloads/mistralObservability/backendForTracing/fullApp/frontend/src/routes/evaluations.tsx) | Renders remediation cards with "Create GitHub PR" and "Apply Fix" actions. |

---

## 4. Step-by-Step Implementation Logic

### Step 1: Environment & Configuration Setup
The engine reads from `backend/.env`:
```env
# GitHub & GitOps Settings
GITHUB_PAT=ghp_your_github_personal_access_token
DEFAULT_GITHUB_REPO=culturalLife/fixAgentTesting
MISTRAL_GITHUB_CONNECTOR_ID=019d8b52-6f1c-72db-97bf-7284f2bf5ead
```

### Step 2: Target File Discovery on GitHub
When a defect is flagged for a component (e.g. `ecommerce_agent` or `claims_verification`):
1. **GitHub Code Search API**: Searches the repo for symbol definitions matching the failing component name.
2. **Keyword Token Search**: Searches for split tokens (e.g. `verification`, `claims`, `agent`).
3. **Repository Tree Inspection**: Lists repository files recursively via `GET /repos/{owner}/{repo}/git/trees/{branch}?recursive=1` and matches relevant files.

### Step 3: In-Context Code Patch Synthesis (`codestral-latest`)
Instead of generating generic pseudocode, `codestral-latest` receives:
- **Evaluation Diagnosis**: The exact judge failures, root causes, and suggested actions.
- **Live File Content**: The actual source code of the discovered file from GitHub.
- **Output Schema**:
```json
{
  "root_cause": "Explanation of defect in the source code",
  "patch_type": "PROMPT_INSTRUCTION_FIX | TOOL_SCHEMA_OR_PARAMETER_FIX | HANDOFF_STATE_FIX",
  "code_fix": {
    "language": "python",
    "before": "def extract_order_id(text):\n    return None",
    "after": "def extract_order_id(text):\n    return re.findall(r'ORD-\\d+', text)[0] if re.findall(r'ORD-\\d+', text) else None",
    "apply_target": "instructions | tools | completion_args",
    "description": "Fixed regular expression extraction for order ID."
  },
  "confidence_score": 0.95
}
```

### Step 4: Surgical Patching & Branching
1. **Exact Substring Match**: Replaces `code_fix.before` with `code_fix.after`.
2. **Normalized Whitespace Match**: Accounts for line formatting differences.
3. **Branch Creation**: Generates branch `autofix/{clean_component_name}-{trace_id[:6]}-{timestamp}` from base `main` SHA.
4. **Commit Update**: Commits updated file via `PUT /repos/{owner}/{repo}/contents/{path}`.

### Step 5: Pull Request Generation
The agent opens a PR via `POST /repos/{owner}/{repo}/pulls` with an audit-ready description:
- Summary of defect & associated Trace ID.
- Root Cause Analysis & Proposed Action from Judges.
- Diff of the code changes applied.
- Interactive Human-In-The-Loop review checklist.

---

## 5. Next Steps & Execution Plan

1. **Enhance [codestral_service.py](file:///c:/Users/Himanshu/Downloads/mistralObservability/backendForTracing/fullApp/backend/app/services/codestral_service.py)**:
   - Accept optional `file_content` in `synthesize_agent_remediation()` so Codestral matches against the real repository code verbatim.
2. **Integrate Remote Lookup into Auto-Fix Pipeline**:
   - Link `AutoFixGitOpsService.find_target_file()` and file retrieval prior to code synthesis.
3. **Update Frontend [evaluations.tsx](file:///c:/Users/Himanshu/Downloads/mistralObservability/backendForTracing/fullApp/frontend/src/routes/evaluations.tsx)**:
   - Add a direct **"Create GitHub PR"** button with live progress spinner and instant PR link display.
4. **Add Frontend API Client Call** in [api.ts](file:///c:/Users/Himanshu/Downloads/mistralObservability/backendForTracing/fullApp/frontend/src/lib/obs/api.ts):
   - Expose `applyGitOpsFix()` calling `POST /api/v1/gitops/apply-fix`.
