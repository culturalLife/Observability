# ⚡ Mistral Vibe Activation & Execution Specification

- **Module**: Automated Pre-Flight Verification Engine
- **Engine Binary**: Mistral Vibe CLI (`vibe 2.24.1` at `C:\Users\Himanshu\.local\bin\vibe.EXE`)
- **Integration Target**: Direct Repository Execution (`LOCAL_REPO_PATH`)
- **Contract Schema**: `ApiVerifyFixRequest` ➔ `ApiVerifyFixResponse`

---

## 1. Activation Chain & File Locations

When an operator clicks **"Run Local Verification"** (or **"Re-run Verification"**) on an auto-fix card, the request traverses the following execution path:

```
[UI Trigger] frontend/src/routes/evaluations.tsx
     │  POST /api/gitops/verify-fix
     ▼
[FastAPI Route] backend/app/api/v1/routes/gitops.py
     │  verify_gitops_fix(req: VerifyFixRequest)
     ▼
[Coordinator] backend/app/services/gitops_service.py
     │  gitops_service.verify_autofix(...)
     ▼
[Core Engine] backend/app/services/vibe_verification_service.py
     │  VibeVerificationEngine.verify_patch_with_vibe(...)
     ▼
[CLI Subprocess] C:\Users\Himanshu\.local\bin\vibe.EXE
```

### File Locations & Subsystems:
* **UI Trigger**: [`frontend/src/routes/evaluations.tsx`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/frontend/src/routes/evaluations.tsx)
* **API Route Handler**: [`backend/app/api/v1/routes/gitops.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/api/v1/routes/gitops.py)
* **GitOps Coordinator**: [`backend/app/services/gitops_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/gitops_service.py)
* **Core Verification Engine**: [`backend/app/services/vibe_verification_service.py`](file:///c:/Users/Himanshu/Downloads/mistralObservability/observability-auto-fix/backend/app/services/vibe_verification_service.py)
* **Vibe Executable**: `C:\Users\Himanshu\.local\bin\vibe.EXE`

---

## 2. Folder Approvals, Permissions & Scope

Because Mistral Vibe is spawned non-interactively as a headless backend subprocess, three CLI security and permission flags are passed:

```bash
vibe -p "<vibe_prompt>" \
     --workdir "C:/Users/Himanshu/Downloads/Document-Ai-branch-vm2/backend-v2/trial-workflow" \
     --trust \
     --auto-approve \
     --output text
```

| Flag | Purpose | Security & Execution Behavior |
| :--- | :--- | :--- |
| **`--workdir <path>`** | **Target Scope** | Anchors Vibe to operate strictly within the target repository (`LOCAL_REPO_PATH`), preventing unauthorized edits outside the project. |
| **`--trust`** | **Folder Approval** | Bypasses Vibe's `Do you trust this directory? [y/N]` interactive prompt, authorizing headless execution. |
| **`--auto-approve`** | **Tool Approval** | Pre-approves all file modifications (`read_file`, `edit_file`) and shell executions (`bash`, `python`), eliminating terminal `[Y/n]` stalls. |
| **`--output text`** | **Output Mode** | Streams raw text transcript and JSON verdict back to the Python runner. |

### Environment Variables Injected:
* `MISTRAL_API_KEY`: Extracted cleanly from `.env` and injected into the subprocess for Codestral reasoning.
* `PYTHONUNBUFFERED=1`: Ensures real-time stdout/stderr capture without OS buffer delays.

---

## 3. Input Parameters & Context Provided

The `verify_patch_with_vibe(...)` function receives the following structured parameters:

```python
def verify_patch_with_vibe(
    self,
    target_file: str,
    failing_component: str = "",
    root_cause: str = "",
    actionable_fix: str = "",
    callable_metadata: Optional[Dict[str, Any]] = None,
    custom_repo_path: Optional[str] = None,
    synthetic_test_inputs: Optional[List[Dict[str, Any]]] = None,
    target_agent_id: Optional[str] = None,
    patch_type: str = "CODE_LOGIC_FIX",
    use_sandbox: bool = False,
) -> Dict[str, Any]:
```

| Parameter | Type | Example | Purpose |
| :--- | :--- | :--- | :--- |
| `target_file` | `str` | `"src/examples/ecommerce_claims/activities.py"` | Target source file inside the repo |
| `failing_component` | `str` | `"compliance_reasoning_span"` | Failing workflow activity or agent name |
| `root_cause` | `str` | `"reasoning_summary received as list instead of str"` | Verbal root cause identified by telemetry judges |
| `actionable_fix` | `str` | `"Cast raw_summary to string or extract first element if list"` | Verbal remediation directive (NO code before Agent 1) |
| `callable_metadata` | `dict` | `{"function_name": "assess_compliance", "module_path": "..."}` | AST-resolved function name, enclosing module, async flag |
| `patch_type` | `str` | `"CODE_LOGIC_FIX"` | Patch category |
| `synthetic_test_inputs` | `list` | 3 dynamic scenario objects (Failure, Happy Path, Edge Case) | Test payloads for runtime verification |
| `custom_repo_path` | `str` | `"C:/Users/Himanshu/Downloads/Document-Ai-branch-vm2/backend-v2/trial-workflow"` | Repository working directory |

---

## 4. Instructions & Prompt Synthesized for Vibe

The `_build_vibe_prompt()` function generates an imperative, tool-triggering task directive:

```text
You are Mistral Vibe operating as an automated verification agent.
You have tool execution permissions enabled. Use your tools directly to complete the task.

TASK GOAL: Verify remediation for component 'compliance_reasoning_span' in file 'src/examples/ecommerce_claims/activities.py'.

ROOT CAUSE DIAGNOSIS:
Pydantic validation error: 'reasoning_summary' received as list instead of str.

PROPOSED CODE REMEDIATION:
Target File: src/examples/ecommerce_claims/activities.py
<<< BEFORE:
[Buggy code snippet]
>>> AFTER:
[Corrected code snippet]

DYNAMIC SYNTHETIC TEST SCENARIOS (3 Input Sets):
[JSON array containing Trace Failure, Happy Path, and Boundary Edge Case]

ENVIRONMENT & RUNTIME REQUIREMENTS:
- You MUST run Python commands and scripts using: `uv run python`
- Ensure the repository `src/` directory is on sys.path (`import sys; sys.path.insert(0, 'src')`).
- All workflow dependencies are installed under `uv run python`. Do NOT use bare system python.

INSTRUCTIONS FOR TOOL EXECUTION:
1. USE YOUR FILE TOOLS to open 'src/examples/ecommerce_claims/activities.py'.
2. Locate the BEFORE code snippet and replace it with the AFTER snippet.
3. USE YOUR SHELL TOOL to check that Python compiles the file cleanly without SyntaxError using `uv run python`.
4. USE YOUR SHELL / PYTHON TOOLS to run the affected activity with EACH of the 3 synthetic test input sets using `uv run python`.
5. Verify that all 3 scenarios run without runtime exceptions and return valid Pydantic models or dicts.
6. Print your final conclusion at the very end as a structured JSON block fenced with ```json verification_summary:
```

---

## 5. Output Format & Response Contract (`ApiVerifyFixResponse`)

After Vibe finishes its tool execution loop, `_parse_vibe_output()` parses the fenced JSON block and returns the complete verification report to the frontend:

```json
{
  "overall_passed": true,
  "duration_ms": 128505,
  "target_file": "src/examples/ecommerce_claims/activities.py",
  "resolved_file": "src/examples/ecommerce_claims/activities.py",
  "toolchain": "mistral-vibe-cli (uv)",
  "toolchain_error": null,
  "checks": [
    {
      "check": "vibe_agent_init",
      "name": "Mistral Vibe Agent Initialisation",
      "passed": true,
      "detail": "Initialized Mistral Vibe CLI in repository (`trial-workflow`)."
    },
    {
      "check": "vibe_code_patch",
      "name": "Mistral Vibe Semantic Patch Application",
      "passed": true,
      "detail": "Vibe agent applied patch to `src/examples/ecommerce_claims/activities.py`."
    },
    {
      "check": "vibe_test_execution",
      "name": "Mistral Vibe Dynamic Scenario Verification (3 Input Sets)",
      "passed": true,
      "exit_code": 0,
      "command": "vibe -p '<task>' --workdir trial-workflow --trust --auto-approve",
      "duration_seconds": 128.5,
      "detail": "The remediation for 'compliance_reasoning_span' in 'src/examples/ecommerce_claims/activities.py' has been successfully verified...",
      "input_set_results": [
        {
          "input_set_id": 1,
          "description": "Trace failure scenario",
          "passed": true,
          "error": null,
          "return_value": "{\"is_eligible\": true, \"risk_score\": 0.1, ...}"
        },
        {
          "input_set_id": 2,
          "description": "Happy path scenario",
          "passed": true,
          "error": null,
          "return_value": "{\"is_eligible\": false, \"risk_score\": 0.8, ...}"
        },
        {
          "input_set_id": 3,
          "description": "Edge case scenario",
          "passed": true,
          "error": null,
          "return_value": "{\"is_eligible\": false, \"risk_score\": 0.0, ...}"
        }
      ]
    }
  ],
  "combined_logs": "..."
}
```

---

## 6. How the Frontend Renders the Verification

1. **Badge Display**: If `overall_passed: true`, the UI displays a green **"All Checks Passed (128505ms)"** badge.
2. **Step Pills**:
   - `✓ Mistral Vibe Agent Initialisation`
   - `✓ Mistral Vibe Semantic Patch Application`
   - `✓ Mistral Vibe Dynamic Scenario Verification (3 Input Sets)`
3. **Scenario Cards**: Displays collapsible cards for each of the 3 input sets showing pass/fail status and return values.
4. **GitOps Gate**: Enables the purple **"Approve & Open PR (GitHub)"** button to proceed with PR creation.
