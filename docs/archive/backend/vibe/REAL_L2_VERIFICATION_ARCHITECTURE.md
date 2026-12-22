# 🛠️ Autonomous Mistral Vibe Verification Engine: Architecture & Developer Guide

---

> [!IMPORTANT]
> **Architecture Evolution: Mistral Vibe CLI Agent Active**
> The initial bespoke regex/anchor-matching script runner in `verification_service.py` is **deprecated** and superseded by the **Mistral Vibe CLI Agent (`vibe 2.24.1`)** implemented in [`backend/app/services/vibe_verification_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/vibe_verification_service.py).
> 
> **Why Mistral Vibe?**
> 1. **Semantic Code Editing**: Replaces brittle substring/regex anchor matching with LLM-driven file modification tools that adapt to indentation and formatting.
> 2. **Native Environment Execution**: Runs directly inside the target repository (`LOCAL_REPO_PATH`) using the existing virtual environment (`.venv` / `uv`), avoiding unnecessary file copying.
> 3. **Autonomous Dynamic Verification**: Executes affected workflow functions with dynamic synthetic scenarios (Trace Failure, Happy Path, Boundary Edge Case) and returns structured verdicts.

---

## 1. Executive Summary & Pipeline Architecture

The **Mistral Vibe Verification Engine** is the automated pre-flight validation gate for AI-synthesized code patches. Before any Human-In-The-Loop developer is asked to approve and open a Pull Request, Mistral Vibe validates that the remediation compiles and runs cleanly against 3 dynamic test scenarios.

```
                           ┌──────────────────────────────────────────────┐
                           │      Remediation Proposed by Fix Agent       │
                           │   • Patch Snippets (before ➔ after)          │
                           │   • 3 Dynamic Synthetic Test Inputs          │
                           └──────────────────────┬───────────────────────┘
                                                  │
                                       [Run Local Verification]
                                                  │
                                                  ▼
                           ┌──────────────────────────────────────────────┐
                           │            Routing & Classification          │
                           └──────────────┬────────────────┬──────────────┘
                                          │                │
                             Platform Agent?              Python Activity?
                            (`target_agent_id`)          (`failing_component`)
                                          │                │
                                          ▼                ▼
                           ┌──────────────────────┐  ┌──────────────────────────┐
                           │   Cloud Agent Path   │  │  Mistral Vibe CLI Agent  │
                           │(AgentConversation-   │  │ (Direct / Sandbox Repo   │
                           │      Verifier)       │  │    Execution Pipeline)   │
                           └──────────────────────┘  └─────────────┬────────────┘
                                                                   │
                                                                   ▼
                                                     ┌──────────────────────────┐
                                                     │ 1. Locate & Apply Patch  │
                                                     │ 2. Validate Syntax & AST │
                                                     │ 3. Run 3 Test Scenarios  │
                                                     │ 4. Structured JSON Return│
                                                     └──────────────────────────┘
```

---

## 2. Mistral Vibe Mechanics & Security Model

### Permissions & Non-Interactive Execution
Mistral Vibe has safety mechanisms that require explicit configuration for headless backend execution:

| Flag | Purpose | Behavior in Pipeline |
| :--- | :--- | :--- |
| **`--trust`** | **Directory Trust** | Authorizes the target repository for execution without interactive terminal prompts (`Do you trust this directory?`). |
| **`--auto-approve`** | **Tool Permission** | Automatically permits all file write operations and bash/python commands without waiting for human terminal input. |
| **`--workdir <dir>`** | **Working Directory** | Anchors Vibe's execution directly to the root of the target project (`LOCAL_REPO_PATH`). |
| **`-p "<prompt>"`** | **Programmatic Mode** | Runs the task in single-shot programmatic mode and streams/returns stdout text. |

### Execution Environments: Direct vs. Sandboxed
* **Direct Mode (`use_sandbox=False`, Default)**:
  - Operates directly inside the target repository path (`LOCAL_REPO_PATH`).
  - Instantly reuses existing `.venv` / `uv` dependencies without file copy overhead.
* **Sandbox Mode (`use_sandbox=True`, Optional)**:
  - Copies project files to `tempfile.gettempdir()/mistral_vibe_sandboxes/sandbox_<id>`.
  - Cleans up automatically in a `finally:` block.

---

## 3. Dynamic 3-Scenario Verification Loop

The Fix Agent provides 3 semantically grounded test input sets passed to Mistral Vibe:

1. **Set 1: Trace Anomaly Mirror**: Reproduces the exact input payload and edge condition that triggered the failure in production telemetry.
2. **Set 2: Standard Happy Path**: Validates that normal workflow executions remain stable and have not regressed.
3. **Set 3: Boundary & Edge Case**: Stresses input boundaries (null values, maximum amounts, unexpected types).

All 3 scenarios must complete without runtime exceptions and return valid Pydantic models for `overall_passed: true`.

---

## 4. Developer Guide: How to Use & Debug

### Method 1: Interactive UI (Auto-Fix Studio)
1. Open the UI at `http://localhost:5173/evaluations`.
2. Find any evaluated trace with failure diagnostics.
3. Click **"Propose Code Fix (Mistral Agent)"** (Phase 1).
4. Review the comparative diff, then click **"Run Local Verification"** (Phase 2.5).
5. The UI automatically displays the live execution cards, duration, and test status pills.
6. Once verified, click **"Approve & Open PR"** (Phase 2).

### Method 2: Terminal / Scratch Test Script
To run an automated test verification directly from your shell:

```bash
cd observability-auto-fix
python scratch/test_vibe_verification_service.py
```

### Method 3: Direct API Invocation (`curl` / Postman)
```bash
POST http://localhost:8001/api/gitops/verify-fix
Content-Type: application/json

{
  "target_file": "src/examples/ecommerce_claims/activities.py",
  "code_fix": {
    "before": "def sample():\n    return False",
    "after": "def sample():\n    return True"
  },
  "failing_component": "VerificationToolAgent",
  "root_cause": "Returned False instead of True for valid orders",
  "synthetic_test_inputs": {
    "VerificationToolAgent": [
      {
        "input_set_id": 1,
        "description": "Trace Failure Scenario",
        "scenario_rationale": "Verifies valid order returns True",
        "inputs": {"order_id": "ord-123"}
      }
    ]
  }
}
```

---

## 5. Key Implementation Files

1. **[`backend/app/services/vibe_verification_service.py`](file:///backend/app/services/vibe_verification_service.py)** (*ACTIVE PRIMARY*):
   - Mistral Vibe CLI agent orchestration (`verify_patch_with_vibe`)
   - Toolchain and Python executable resolution (`_detect_python_executable`)
   - Imperative prompt synthesis with 3 dynamic scenario sets
   - Vibe CLI execution with `--trust --auto-approve --workdir`
   - Structured JSON response parsing conforming to `ApiVerifyFixResponse`
2. **[`backend/app/services/agent_verification_service.py`](file:///backend/app/services/agent_verification_service.py)**:
   - Mistral Cloud agent cloning, conversational test execution, response quality assertion, and automated teardown for platform agents (`ag_` IDs).
3. **[`backend/app/services/gitops_service.py`](file:///backend/app/services/gitops_service.py)**:
   - Coordinates Phase 1 proposal, Phase 2.5 verification, and Phase 2 PR creation.
4. **[`backend/app/services/verification_service.py`](file:///backend/app/services/verification_service.py)** (*DEPRECATED / LEGACY*):
   - Historical regex/anchor matching and static runner generation (kept for audit reference).
5. **[`frontend/src/routes/evaluations.tsx`](file:///frontend/src/routes/evaluations.tsx)**:
   - Auto-Fix Studio interactive UI with live verification badges and test scenario cards.

---

## 6. Common Developer Troubleshooting

* **Issue: `Error: Invalid API key`**:
  - Run `vibe --setup` in terminal or check `~/.vibe/config.toml` to ensure `api_key` under the active provider is configured with your valid Mistral API key (`MISTRAL_API_KEY`).
* **Issue: `Vibe returned conversational advice without editing files`**:
  - Ensure the task prompt uses imperative instructions (`USE YOUR FILE TOOLS to...`) and that `--auto-approve` is passed.
* **Issue: `Target directory not found`**:
  - Verify that `LOCAL_REPO_PATH` in `backend/.env` points to an existing absolute directory path on your machine.
