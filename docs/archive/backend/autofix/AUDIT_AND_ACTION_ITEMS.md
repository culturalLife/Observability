# 🚨 Auto-Fix Pipeline Audit & Actionable Items

- **Date**: August 18, 2026 @ 02:18 AM IST
- **Tag**: `TAG: LATEST_AUTOFIX_AUDIT_V2`
- **Status**: `AUDITED & FLAGGED FOR ACTION`

---

## 🚩 Flagged Critical Action Items

### 🔴 ACTION ITEM 1: Connect `synthesize_code_patch()` into the Synthesis Flow
- **Audit Finding**: `synthesize_code_patch()` in `codestral_service.py` is currently unused / dead code. The agent-based tool call is non-deterministic.
- **Action Needed**: In `propose_fix()`, if the Fix Agent does not return a verbatim matching `before` snippet, automatically fetch the target file content from GitHub and invoke `synthesize_code_patch(failing_component, anomaly_category, eval_summary, file_content, target_file, trace_id, prerequisites)` as an infallible fallback.

### 🔴 ACTION ITEM 2: Dual-Track Remediation Routing
- **Audit Finding**: Workflow activities / tools (like `VerificationToolAgent`, `check_warehouse_inventory`) in `activities.py` were receiving `"VerificationToolAgent"` as `target_agent_id`, prompting users to click `[Update Agent (Mistral API)]` which resulted in `404 Not Found`.
- **Resolution Applied**:
  - `target_agent_id` is now strictly restricted to verified platform agent IDs starting with `ag_`.
  - Python codebase activities receive `target_agent_id = None`.
  - Frontend only renders `[Update Agent (Mistral API)]` for real platform agents (`ag_...`). For Python code components, it directs the user to the `[Propose Code Fix]` GitOps flow.

### 🔴 ACTION ITEM 3: Deterministic GitHub PR Fallback in Phase 2
- **Audit Finding**: In Phase 2 (`apply_fix`), if the Mistral Fix Agent conversation emitted JSON without executing the GitHub connector tools, the UI showed `Pull Request # Published Successfully` (with a blank number) while no PR actually existed on GitHub.
- **Resolution Applied**:
  - Implemented `_apply_fix_via_github_api()` in `fix_agent_service.py`.
  - If the agent response does not include a valid `pr_url` and `pr_number`, the engine automatically creates the branch, commits the file replacement, and publishes the Pull Request directly via GitHub REST API using `GITHUB_PAT`.
  - Tested and verified on GitHub (Pull Request #2 created successfully on `culturalLife/fixAgentTesting`).
  - Frontend guarded to only display the success outcome card when `pr_url` or `pr_number` is present.

---

## 1. Audit: Does Codestral Actually Get the Real Source Code?

### Finding: Two separate synthesis engines exist, serving different targets:

---

### Path A: `synthesize_agent_remediation()` (Codestral — Agent/Prompt-level diagnosis)

> [`backend/app/services/codestral_service.py`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/backend/app/services/codestral_service.py#L58-L155)

| What it receives | Source |
|:---|:---|
| Judge verdicts (6 judges) | `eval_summary` from `trace_eval_service` |
| Agent instructions/prompt | Fetched live from `client.beta.agents.get()` (Mistral Agents SDK) |
| Tool schemas | From agent config |
| Trace telemetry (tool calls, handoffs, exceptions) | Built from raw spans |
| **Actual source code from GitHub** | ❌ **NOT included** |

**Verdict**: Diagnoses *what's wrong with a Mistral Cloud Agent's prompt/instructions* — it analyzes the agent's instructions/tool configuration against runtime trace failures.

---

### Path B: `synthesize_code_patch()` (Codestral — Surgical code patching)

> [`backend/app/services/codestral_service.py`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/backend/app/services/codestral_service.py#L191-L279)

| What it receives | Source |
|:---|:---|
| Judge verdicts | `eval_summary` |
| **Full source file content** | `file_content` parameter — ✅ **real code** |
| File path in repository | `file_path` parameter |
| Trace context | `prerequisites` |

**Verdict**: Injects the **real source code** directly into Codestral's prompt to generate verbatim `before`/`after` surgical replacements.

---

### Path C: `propose_fix()` via Fix Agent (Mistral Platform Agent — MCP GitHub Connector)

> [`backend/app/services/fix_agent_service.py`](file:///c:/Users/himan/Downloads/Mistral-Observability-himanshu/backend/app/services/fix_agent_service.py#L236-L308)

| What it receives | Source |
|:---|:---|
| Judge verdicts | JSON-serialized into agent conversation |
| Trace prerequisites | JSON-serialized into agent conversation |
| **Source code from GitHub** | ✅ Agent fetches it via MCP tool (`get_file_contents`) |
| Component name, anomaly type | From remediation card |

---

## 2. Dual-Track Remediation Matrix

| Scenario | Component Example | Target Location | Remediation Mechanism | UI Action |
|:---|:---|:---|:---|:---|
| **Mistral Cloud Agent** | `Intake Agent` (`ag_019f...`) | Mistral Platform API | `PATCH /api/agents/{id}` | Click **`[Update Agent (Mistral API)]`** |
| **Python Code Component** | `VerificationToolAgent`, `activities.py` | GitHub Repository | GitOps PR (Branch + Commit + PR) | Click **`[Propose Code Fix]`** ➔ **`[Approve & Open PR]`** |

---

## 3. End-to-End Workflow Diagram

```
┌─────────────────────────────────────────────────────────────────────────────────────────────┐
│  END-TO-END DATA FLOW & REMEDIATION LIFECYCLE                                              │
├─────────────────────────────────────────────────────────────────────────────────────────────┤
│                                                                                             │
│  Step 1: "Run Auto-Fix Scan" → POST /api/evaluations/batch                                 │
│          ├─ Evaluates 6 LLM judges on trace execution units                                 │
│          ├─ Flags anomalies (score < 2.5, INVALID_ARGUMENTS, GOAL_FAILED)                   │
│          └─ Runs synthesize_agent_remediation() for prompt analysis                         │
│                                                                                             │
│  Step 2: "Propose Code Fix (Mistral Agent)" → POST /api/gitops/propose-fix                  │
│          ├─ Fix Agent fetches real file via MCP get_file_contents                           │
│          ├─ Fallback: Resolves file content + runs synthesize_code_patch()                  │
│          └─ Returns structured proposal { before, after, target_file, pr_title }            │
│                                                                                             │
│  Step 3: Human reviews proposal in UI → clicks "Approve & Open PR"                          │
│          └─ POST /api/gitops/apply-fix                                                      │
│              ├─ Fix Agent attempts branch creation + commit + PR via connector              │
│              ├─ Fallback: _apply_fix_via_github_api() executes direct REST PR creation      │
│              └─ Returns { pr_url, pr_number, branch, commit_sha }                           │
│                                                                                             │
└─────────────────────────────────────────────────────────────────────────────────────────────┘
```
