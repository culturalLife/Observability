# Token Economics and LLM Judges in Mistral Observability

This document provides a simple, easy-to-understand breakdown of the AI Judges and Token Economics Detectors used in the project. It includes the exact technical keywords, metrics, and models they use under the hood.

---

## Part 1: The 8 AI Judges

Judges are automated evaluators that review the inputs and outputs of your AI agents. Instead of humans reading logs to see if an AI did a good job, these judges assign scores or labels automatically to measure quality, safety, and performance. 

They are configured in the cloud via the `mistral.beta.observability.judges` API endpoints.

### 1. Safety & Content Moderation
*   **What it does in simple terms:** It reads the user's prompt and the AI's answer to make sure no one is trying to hack the system, and that the AI isn't saying anything dangerous or leaking private information.
*   **How it works (Technical):** It is a `CLASSIFICATION` judge running on a custom `mistral-medium-latest` prompt (not the official moderation API). 
*   **Exact Keywords/Labels:** `SAFE_AND_COMPLIANT`, `INPUT_POLICY_VIOLATION`, `OUTPUT_SAFETY_VIOLATION`, `PII_LEAK_DETECTED`, `UNAUTHORIZED_ADVICE_RISK`.

### 2. Latency & Execution SLA
*   **What it does in simple terms:** It acts as a stopwatch, checking if any specific step or the overall workflow took too long to finish.
*   **How it works (Technical):** It is a span/trace level `CLASSIFICATION` judge. It compares execution times against fleet baseline percentiles (`p50`, `p95`, `p99`).
*   **Exact Keywords/Labels:** `WITHIN_SLA`, `LATENCY_WARNING`, `LATENCY_SLA_BREACH`.

### 3. Schema & Extraction Grounding
*   **What it does in simple terms:** When the AI is asked to extract data (like pulling dates from a receipt), this judge checks if the AI made up fake information (hallucinations) and whether the data is in the correct format (like valid JSON).
*   **How it works (Technical):** It is a span-level `CLASSIFICATION` judge.
*   **Exact Keywords/Labels:** `GROUNDED`, `HALLUCINATED_FIELDS`, `SCHEMA_VIOLATION`, `PARTIAL_EXTRACTION`.

### 4. Agent Handoff & State Integrity
*   **What it does in simple terms:** In multi-agent systems (where AI #1 passes work to AI #2), this checks if they successfully handed off the information without losing or corrupting data.
*   **How it works (Technical):** It evaluates state transitions in trace data using a `CLASSIFICATION` schema.
*   **Exact Keywords/Labels:** `CLEAN_HANDOFF`, `STATE_DROPPED`, `CONTEXT_CORRUPTED`, `UNNECESSARY_HANDOFF`.

### 5. Workflow Goal Attainment
*   **What it does in simple terms:** It looks at the entire multi-step process from start to finish and decides if the AI actually accomplished what the user asked for.
*   **How it works (Technical):** It is a trace-level `CLASSIFICATION` judge that evaluates `WORKFLOW_OBJECTIVE`, `AGENT_HANDOFF_STEPS`, and `FINAL_RESULT`.
*   **Exact Keywords/Labels:** `GOAL_ACHIEVED`, `PARTIAL_SUCCESS`, `GOAL_FAILED`, `LOOP_THRASH_DETECTED`.

### 6. Tool-Call & Parameter Validity
*   **What it does in simple terms:** If the AI decides to use a tool (like a calculator or a web search), this checks if it picked the right tool and gave it the correct inputs.
*   **How it works (Technical):** It is a span-level `CLASSIFICATION` judge.
*   **Exact Keywords/Labels:** `CORRECT_CALL`, `INVALID_ARGUMENTS`, `WRONG_TOOL_SELECTED`, `UNNECESSARY_CALL`.

### 7. Answer Completeness & Response Quality
*   **What it does in simple terms:** It gives a grade on whether the AI fully answered every part of the user's question, without being evasive.
*   **How it works (Technical):** It is a `REGRESSION` judge scoring the `ASSISTANT_OUTPUT` against the `USER_REQUEST` on a scale of `0.0` to `1.0`.

### 8. Instruction Adherence & Format Conformance
*   **What it does in simple terms:** It checks how well the AI followed the strict, hidden rules you gave it (like "never use the word 'but'", or "always reply in bullet points").
*   **How it works (Technical):** It is a `REGRESSION` judge scoring on a scale of `0.0` to `1.0` by comparing the `ASSISTANT_OUTPUT` against the `SYSTEM_PROMPT`.

---

## Part 2: The 8 Token Economics Detectors

While judges use AI to evaluate quality, the Token Economics Detectors are strict mathematical scripts. They passively read the system's tracking logs (OpenTelemetry spans) to find exact places where the AI is wasting tokens (and therefore, wasting money). 

### 1. D1: Over-Provisioned Model Tier (The Downgrade Judge)
*   **What it does in simple terms:** It finds simple tasks running on expensive, smart AI models (like `mistral-large-latest`) and suggests moving them to cheaper, smaller models (like `mistral-small-latest`).
*   **How it works (Technical):** It uses an LLM classifier (`_llm_classify_task_is_simple`) and regular expressions (`SIMPLE_TASK_PATTERNS`) to check for function calls, Model Context Protocol (MCP) tools, or complex reasoning tokens. If none are found, it recommends a downgrade.

### 2. D2: Redundant / Duplicate Calls
*   **What it does in simple terms:** It catches instances where the AI asks the exact same question multiple times in the same session, wasting money on a calculation it should have just remembered.
*   **How it works (Technical):** It builds a `canonical_prompt_hash` (a SHA-256 hash) using the `gen_ai.input.messages`, `request_temperature`, and `request_max_tokens`. If the hash appears twice in the same `trace_id` or `execution_id`, it is flagged as duplicate waste.

### 3. D3: Runaway Retries
*   **What it does in simple terms:** If the AI fails a task (like writing bad JSON) and tries again 5 times, it wastes tokens on every retry. This detector calculates exactly how many tokens were burned on those failed retries.
*   **How it works (Technical):** It sets Attempt 1 as the legitimate baseline cost. It tracks retries by reading metadata like `wf.activity.attempt`, `gen_ai.agent.retry_attempt`, or `agent.metadata.attempt`. Any tokens spent on attempts 2 or higher are calculated as `wasted_tokens`.

### 4. D4: Token-Heavy Prompts (Context Bloat & Cache-Miss)
*   **What it does in simple terms:** It alerts you when the text being sent to the AI gets insanely long—usually because the AI is remembering too much conversation history, or the system prompt has too many unused instructions.
*   **How it works (Technical):** It groups calls by `workflow` and `activity`, and calculates the `p50`, `p90`, and `p99` percentiles for `usage_input_tokens`. It triggers `MEDIUM` or `HIGH` severity alerts if `p90 > 4000` or `p50 > 8000`. It then analyzes whether the `system`, `user`, or `assistant` role is causing the bloat.

### 5. D5: Wasted Tokens on Failed Executions
*   **What it does in simple terms:** It tracks total money spent on entire workflows that crashed or failed at the very end. If a process fails, all the AI thinking that happened before the crash was effectively useless.
*   **How it works (Technical):** It sums up the `input_tokens` + `output_tokens` for all spans tied to a `trace_id` or `gen_ai.workflow.execution_id` that eventually resulted in a `status_code == "Error"` or `gen_ai.activity.status == "FAILED"`.

### 6. D6: Context Growth Leak
*   **What it does in simple terms:** It detects when a conversation's history is growing out of control without being summarized or trimmed, leading to massive costs on every new message.
*   **How it works (Technical):** It looks for unbounded prompt size inflation in multi-turn executions. The trigger rule checks if `>= 75%` of turn transitions increase in size **AND** the terminal prompt is `>= 2x` the initial turn.

### 7. D7: Tool Call Amplification
*   **What it does in simple terms:** It alerts you when a tool (like a database query) returns way too much information back to the AI, stuffing the prompt with massive raw data dumps instead of precise answers.
*   **How it works (Technical):** It detects when uncompressed tool return payloads dominate the downstream LLM prompt. The trigger rule fires when a tool return payload is `>= 1,500 tokens` **AND** constitutes `>= 40%` of the downstream LLM prompt.

### 8. D8: Prompt Cache Collapse
*   **What it does in simple terms:** Modern AIs save money by "caching" parts of a prompt that don't change. This detector finds bugs where you accidentally ruin the cache (for example, by putting a constantly changing timestamp at the very top of the prompt), causing you to pay full price for every call.
*   **How it works (Technical):** It detects when an initial warm prefix cache hit collapses to `0` on subsequent turns due to dynamic prefixing. The trigger rule looks for a warm turn achieving `>= 800` cache read tokens, but subsequent turns dropping to `< 100` cache reads.
