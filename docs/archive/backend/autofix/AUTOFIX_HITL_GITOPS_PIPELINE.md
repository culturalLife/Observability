# 🛠️ Mistral Observability: Autonomous Auto-Fix & 2-Phase HITL GitOps Pipeline

- **Date**: August 18, 2026
- **Time**: 01:50 AM IST (UTC+05:30)
- **Latest Tag**: `TAG: LATEST_AUTOFIX_HITL_GITOPS_V1`
- **Starting Point Status**: `PRODUCTION READY / VERIFIED`

---

## 1. Quick Resume / Current State Snapshot

Use this section to instantly pick up exactly where development left off.

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│  ACTIVE ENVIRONMENT & ASSETS SNAPSHOT                                                  │
├────────────────────────────────────────────────────────────────────────────────────────┤
│  • Fix Agent ID:        ag_01a0115b262d72459f2b1ac03244e0c9 (Persisted in backend/.env)│
│  • Agent Model:         mistral-medium-latest                                          │
│  • Agent Name:          Mistral Observability Auto-Fix Agent                           │
│  • GitHub Connector ID: 019d8b52-6f1c-72db-97bf-7284f2bf5ead (MCP GitHub integration)  │
│  • Target Repository:   culturalLife/fixAgentTesting                                   │
│  • Synthesis Engine:    codestral-latest                                               │
│  • Workflow Mode:       2-Phase Human-In-The-Loop (Propose Fix -> Approve & Open PR)  │
│  • Backend Server:      http://localhost:8001 (FastAPI / PySpark)                      │
│  • Frontend Studio:     http://localhost:5173/evaluations (Auto-Fix Studio)            │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## 2. Historical Issues Encountered & Resolved

| # | Issue / Anomaly | Root Cause | Resolution Applied |
| :--- | :--- | :--- | :--- |
| **1** | `"Could not locate target source file for component 'VerificationToolAgent'"` | Discovery heuristic only searched snake_case; failed on PascalCase tokens. | Implemented regex tokenization `r'[A-Za-z][a-z]+|[A-Z]+(?=[A-Z][a-z]\|\d\|\W\|$)|[0-9]+'` with stop-word filtering. |
| **2** | `UnboundLocalError: _origin / clean_name` | Variable scoping mismatch inside error handler in `gitops_service.py`. | Standardized function-scoped `_origin` logging variables. |
| **3** | Branch Pollution & Autonomous PR spam | Previous design created new Git branches autonomously upon every telemetry anomaly. | Migrated to **Human-In-The-Loop (HITL)** 2-Phase pipeline: Phase 1 is read-only (diff preview); Phase 2 (branch/commit/PR) requires explicit human button click. |
| **4** | UI Clutter on Evaluations Page | Fix cards contained dense JSON dumps, judge tables, and trace logs on a single view. | Redesigned into a **2-Column Comparative Layout** (`The Issue (What Failed)` vs `Recommended Fix Strategy`), added collapsible **Execution Units History**, and built an interactive **Code Studio** with tabbed Surgical Diff & Full Python Script views. |
| **5** | Hardcoded GitHub API Plumbing | 585 lines of direct `httpx` GitHub API calls in backend with custom SHA tracking. | Replaced with a **Persistent Mistral Platform Agent** with the GitHub MCP Connector attached. The agent natively drives repo tool calls. |
| **6** | TypeScript `exactOptionalPropertyTypes` Compilation Error | `setGitopsCardStates` set `{ error: undefined }` explicitly when resetting state. | Standardized state to `error?: string | null` and reset using `error: null`. |
| **7** | `404 Not Found` on `Update Agent (Mistral API)` | Code activities (`activities.py`) were given string component names as `target_agent_id`. | Strict `target_agent_id` validation: only sets `target_agent_id` if it starts with `ag_`. Guarded UI to only show button for real platform agents. |
| **8** | PR Not Published on GitHub & Blank PR # in UI | Fix Agent conversation returned partial JSON without executing connector PR tools. | Added `_apply_fix_via_github_api()` deterministic fallback in `fix_agent_service.py` to guarantee real PR creation on GitHub. Guarded UI to only display when `pr_url` exists. |

---

## 3. Architecture & 2-Phase HITL Workflow

```mermaid
sequenceDiagram
    autonumber
    actor User as Operator / Developer
    participant UI as Auto-Fix Studio (Frontend)
    participant API as FastAPI Backend (/api/gitops)
    participant Agent as Mistral Fix Agent (mistral-medium-latest)
    participant Connector as Mistral MCP GitHub Connector
    participant GitHub as GitHub Repo (culturalLife/fixAgentTesting)

    Note over User, GitHub: PHASE 1: PROPOSE FIX (Read-Only)
    User->>UI: Clicks "Run Auto-Fix Scan" (8 Judges Evaluate Trace)
    UI->>UI: Displays Comparative Fix Card (Problem vs Solution)
    User->>UI: Clicks "Propose Code Fix (Mistral Agent)"
    UI->>API: POST /api/gitops/propose-fix
    API->>Agent: Send Phase 1 prompt with Trace Diagnostics
    Agent->>Connector: Call github_get_content (Target File)
    Connector->>GitHub: Fetch live source file
    GitHub-->>Connector: Raw code content
    Connector-->>Agent: File content
    Agent->>Agent: Synthesize surgical Before / After patch & PR summary
    Agent-->>API: Phase 1 JSON Proposal (No Git mutations)
    API-->>UI: Return proposal payload
    UI->>UI: Render Proposal Review Banner with Code Diff Preview

    Note over User, GitHub: PHASE 2.5: PRE-FLIGHT VERIFICATION (Mistral Vibe)
    opt Operator clicks "Run Local Verification"
        User->>UI: Clicks "Run Local Verification"
        UI->>API: POST /api/gitops/verify-fix (with proposal & 3 synthetic test sets)
        API->>API: Launch Mistral Vibe CLI (`vibe -p ... --workdir <repo> --trust --auto-approve`)
        API->>API: Vibe applies patch semantically & executes 3 dynamic scenarios
        API-->>UI: Return ApiVerifyFixResponse (overall_passed, checks, test results)
        UI->>UI: Render Live Verification Pills & Scenario Breakdown
    end

    Note over User, GitHub: PHASE 2: HUMAN-IN-THE-LOOP APPROVAL
    alt User Rejects
        User->>UI: Clicks "Dismiss"
        UI->>UI: Reset card state to idle
    else User Approves
        User->>UI: Clicks "Approve & Open PR"
        UI->>API: POST /api/gitops/apply-fix (with approved proposal + verification evidence)
        API->>Agent: Send Phase 2 prompt with Approved Patch
        Agent->>Connector: Call github_create_branch (autofix/component-short_id)
        Connector->>GitHub: Create isolated branch
        Agent->>Connector: Call github_create_or_update_file (Commit patch)
        Connector->>GitHub: Commit modified file
        Agent->>Connector: Call github_create_pull_request
        Connector->>GitHub: Open Pull Request
        GitHub-->>Connector: PR #N Created (HTML URL)
        Connector-->>Agent: PR metadata
        Agent-->>API: Phase 2 JSON Result
        API-->>UI: Return PR link & branch details
        UI->>UI: Render PR Published Outcome Card with live link
    end
```

---

## 4. Key Files and Responsibilities

### Backend
- [`backend/app/services/vibe_verification_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/vibe_verification_service.py):
  - `VibeVerificationEngine`: Orchestrates Mistral Vibe CLI for direct repository pre-flight verification against dynamic 3-scenario test sets.
- [`backend/app/services/fix_agent_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/fix_agent_service.py):
  - `ensure_fix_agent()`: Auto-provisions the `Mistral Observability Auto-Fix Agent` with the GitHub connector attached, caches in memory, and writes `MISTRAL_FIX_AGENT_ID` to `.env`.
  - `propose_fix()`: Phase 1 driver.
  - `apply_fix()`: Phase 2 driver.
  - `get_fix_agent_status()`: Health check for Fix Agent & connector.
- [`backend/app/services/gitops_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/gitops_service.py):
  - Coordinator layer delegating operations to `fix_agent_service` and `vibe_verification_service`.
- [`backend/app/api/v1/routes/gitops.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/api/v1/routes/gitops.py):
  - `POST /api/gitops/propose-fix`: Phase 1 endpoint.
  - `POST /api/gitops/verify-fix`: Phase 2.5 Mistral Vibe verification endpoint.
  - `POST /api/gitops/apply-fix`: Phase 2 endpoint.
  - `GET /api/gitops/agent-status`: Agent readiness status.
  - `GET /api/gitops/status`: Service configuration status.
- [`backend/app/core/config.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/core/config.py):
  - Contains `MISTRAL_FIX_AGENT_ID`, `MISTRAL_GITHUB_CONNECTOR_ID`, `DEFAULT_GITHUB_REPO`, `GITHUB_PAT`, `LOCAL_REPO_PATH`.

### Frontend
- [`frontend/src/routes/evaluations.tsx`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/frontend/src/routes/evaluations.tsx):
  - Auto-Fix Studio page with 2-column comparative layout.
  - Code Patch Studio (Surgical Diff vs. Full Python Script).
  - HITL State Machine (`idle` -> `proposing` -> `proposal review` -> `applying` -> `PR published`).
  - Fix Agent and GitOps Target header status badges.
- [`frontend/src/lib/obs/api.ts`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/frontend/src/lib/obs/api.ts):
  - TypeScript types: `ApiProposeFixRequest`, `ApiProposeFixResponse`, `ApiApplyFixRequest`, `ApiApplyFixResponse`, `ApiFixAgentStatus`.
  - Client functions: `proposeGitOpsFix()`, `applyGitOpsFix()`, `fetchGitOpsAgentStatus()`.
- [`frontend/src/lib/obs/queries.ts`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/frontend/src/lib/obs/queries.ts):
  - React Query hooks: `useProposeGitOpsFix()`, `useApplyGitOpsFix()`, `useGitOpsAgentStatus()`, `useGitOpsStatus()`.
- [`frontend/src/components/obs/AppShell.tsx`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/frontend/src/components/obs/AppShell.tsx):
  - Standardized navigation label to `"Auto-Fix"`.

---

## 5. Verification Commands

```bash
# 1. Backend: Validate Fix Agent Provisioning & Status
cd backend
uv run python -c "
from app.services.fix_agent_service import get_fix_agent_status
print(get_fix_agent_status())
"

# 2. Backend: Test API Route Readiness
uv run python -c "
from fastapi.testclient import TestClient
from app.main import app
client = TestClient(app)
print(client.get('/api/gitops/agent-status').json())
"

# 3. Frontend: TypeScript Strict Build Verification
cd frontend
npx tsc --noEmit

# 4. Running Servers
# Backend:
uv run uvicorn main:app --reload --port 8001
# Frontend:
npm run dev
```

---

## 6. Next Steps & Extension Ideas

When starting the next phase of work, consider:
1. **Multi-File Patch Proposals**: Extend the Fix Agent prompt to support multi-file dependencies if an anomaly spans across multiple activities.
2. **Automated PR Merging**: Add an optional configuration to auto-merge PRs if confidence score exceeds a specified threshold (e.g. `> 0.98`) and CI passes.
3. **Webhook Feedback Loop**: Listen for GitHub PR merge events to automatically mark traces as "Remediated" in the Observability overview.
