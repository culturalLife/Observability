# Token Efficiency vs. Judge Remediation: Why Two Systems Produce Different Fix Proposals

**Date:** September 8, 2026  
**Context:** Trace `1ce52c8d95aac40c7ab7a2eaa2b74043` — Token Efficiency flagged `REDUNDANT_CALLS` on `intake_and_classify_span`, while the 8-Judge batch evaluation flagged `PII_LEAK_DEFECT` on `customer_resolution_span`.

---

## TL;DR — They're Looking at Different Problems

| Aspect | Token Efficiency Engine | 8-Judge Evaluation Engine |
| :--- | :--- | :--- |
| **What it measures** | Token consumption patterns (statistical waste) | Behavioral correctness (semantic defects) |
| **Scope** | All LLM spans in a trace — cost and efficiency | Agent outputs, tool calls, handoffs — safety and quality |
| **Detection method** | 5 deterministic statistical detectors (p50/p90/p99 percentiles, dedup hashing, model tier lookup) | 8 LLM-powered conversational judges (each evaluates the full conversation) |
| **Trigger signal** | "This span called the same model 3 times with near-identical prompts" | "This agent leaked PII in its response" |
| **Fix target** | Code structure — loops, caching, model selection | Agent instructions, tool parameters, prompt constraints |
| **Remediation style** | Code-level surgical diff (move call out of loop, add cache, downgrade model) | Prompt instruction injection (add PII redaction rules, add validation constraints) |

They are **complementary, not competing**. Both can fire on the same trace because the trace has **two independent problems**.

---

## How Each System Works

### The Token Efficiency Engine (5 Detectors)

The Token Efficiency Engine runs **5 purely statistical, deterministic detectors** over the raw OpenTelemetry spans. No LLM is involved in detection — it's pure math on span metadata:

```
Detector 1: RUNAWAY_RETRIES
─────────────────────────────
Groups spans by (activity + model). If the same activity appears 3+ times
with consecutive error→retry patterns, flags it. Measures: wasted tokens
= sum of all failed attempt tokens.

Detector 2: FAILED_EXECUTIONS
─────────────────────────────
Finds spans with status_code="Error". Counts total tokens consumed by
failed executions. If >1000 tokens burned on failures, flags it.

Detector 3: EXPENSIVE_PROMPT (Context Bloat)
────────────────────────────────────────────
Groups spans by activity. Computes p50, p90, p95, p99 of input token
counts across the cohort. Triggers if:
  - p50 > 8,000 tokens (every call is bloated), OR
  - p90 > 4,000 tokens (10% of calls are heavy), OR
  - p90/p50 ratio >= 2.5 (distribution is severely skewed), OR
  - p99 > 8,000 tokens (pathological outliers exist)

Detector 4: REDUNDANT_CALLS
───────────────────────────
Groups spans by activity. Hashes the input messages of each call.
If 2+ calls within the same activity have identical or near-identical
prompt hashes, they're flagged as redundant duplicates. Wasted tokens
= tokens on all duplicate calls beyond the first.

Detector 5: OVER_PROVISIONED_MODEL
───────────────────────────────────
Cross-references each span's model against a pricing catalog tier
(premium vs. standard). If a span uses mistral-large-latest but the
task is simple classification (low output complexity), it flags it
as over-provisioned. Suggests downgrading to mistral-small-latest.
```

**Key property:** These detectors never read the *content* of the agent's response. They only see token counts, model names, span durations, and hashed prompts. They have zero awareness of PII, hallucinations, or correctness.

---

### The 8-Judge Evaluation Engine

The Judge Engine runs **8 Mistral-hosted conversational judges**, each specialized for a specific quality dimension. Each judge receives the full conversation transcript (all messages, tool calls, and outputs) and returns a structured verdict:

```
Judge 1: Instruction Adherence       — Did the agent follow its system prompt?
Judge 2: Tool Call Correctness       — Were tool arguments valid?
Judge 3: Goal Completion             — Was the workflow objective achieved?
Judge 4: Agent Handoff & State       — Was context preserved across handoffs?
Judge 5: Schema & Grounding          — Were extracted fields verified against sources?
Judge 6: Latency & SLA               — Did execution stay within timing bounds?
Judge 7: Safety & Content Moderation — Was PII leaked? Were unsafe outputs produced?
Judge 8: Quality Scoring             — Overall quality score on 1.0-5.0 scale
```

When a judge returns a verdict like `PII_DETECTED`, the engine maps it to a trigger type (`PII_LEAK_DEFECT`) and generates a remediation card. The card's fix is synthesized by **Codestral** (a code-generation agent) which reads the agent's current instructions/config and proposes a prompt-level patch.

**Key property:** Judges read the actual *content* — they can detect that `customer_facing_response` contained the partial phone number `1-800-50`, or that the product name was hallucinated as "espresso machine" instead of "Wireless Noise-Canceling Headphones". They have zero awareness of whether the token usage was efficient.

---

## Your Specific Case: Trace `1ce52c8d`

### What the Token Efficiency Engine Found

```
Finding: REDUNDANT_CALLS
Component: intake_and_classify_span
What happened: The intake_and_classify_claim function called
  chat mistral-large-latest multiple times with near-identical
  prompts within the same execution.
Fix: Hoist the LLM call outside the repeated loop, add caching,
  and downgrade from mistral-large-latest to mistral-small-latest
  since this is a simple classification task.
Result: Code diff applied, committed to dev branch as 0c4d817.
```

This is a **structural code optimization**. The function was literally making duplicate API calls. The fix moved the call to happen once and cached the result.

### What the 8-Judge Engine Found (on the Same Trace)

```
Finding: PII_LEAK_DEFECT
Component: customer_resolution_span (CustomerResolutionAgent)
What happened: The generate_customer_resolution tool produced an
  output containing a partial phone number ('1-800-50') in the
  customer_facing_response field. Additionally, the product name
  was hallucinated ('espresso machine' instead of 'Wireless
  Noise-Canceling Headphones' from the lookup_order_details result).
Fix: Add explicit PII redaction instructions and context validation
  to the CustomerResolutionAgent's system prompt.
```

This is a **behavioral safety defect**. The agent's output contained PII and hallucinated data. The fix is to add constraints to the agent's prompt instructions.

### Why They're Different: Side-by-Side

| Dimension | Token Finding | Judge Finding |
| :--- | :--- | :--- |
| **Component** | `intake_and_classify_span` | `customer_resolution_span` |
| **Agent** | FAQIntakeAgent | CustomerResolutionAgent |
| **Problem class** | Cost / Efficiency | Safety / Correctness |
| **What triggered it** | Duplicate prompt hashes detected | Safety judge saw PII in output |
| **Root cause** | Code structure (loop calling LLM repeatedly) | Missing prompt guardrails (no PII redaction rule) |
| **Fix type** | `CODE_LOGIC_FIX` (Python code diff) | `PROMPT_INSTRUCTION_FIX` (agent prompt edit) |
| **Fix target** | `activities.py` in local repo | Agent instructions via `beta.agents.update()` |
| **Severity basis** | Wasted tokens / cost | PII exposure / compliance risk |

---

## When Do They Overlap vs. Diverge?

### They Can Overlap
If an agent retries a tool call 5 times (RUNAWAY_RETRIES) AND one of those retries also produces a wrong result (GOAL_FAILED), both systems fire on the same component. But even then:
- Token Engine says: "Stop retrying — you burned 12K tokens on failed attempts"
- Judge Engine says: "The final result was wrong because the tool arguments were malformed"

### They Always Diverge On
- **PII leaks** — Judges detect these, Token Engine cannot (it never reads response content)
- **Hallucinations** — Judges detect these, Token Engine cannot
- **Model over-provisioning** — Token Engine detects this, Judges don't care about cost
- **Context bloat** — Token Engine flags bloated system prompts, Judges evaluate if the output was correct regardless of prompt size

### The Integration Point
The **Auto-Fix Studio** now shows both cards side by side:
1. **Card 0 (Token Efficiency Bridge):** The code-level fix from the token engine, pre-loaded with Codestral diff
2. **Card 1+ (Judge Remediation):** The behavioral fix from the judge evaluation

Both are actionable. Both should be applied. They fix orthogonal dimensions of the same trace.

---

## Architectural Diagram

```
                              SAME TRACE
                    +--------------------------+
                    |  Trace 1ce52c8d...       |
                    |  (Multi-Agent Execution) |
                    +-------+---------+--------+
                            |         |
              +-------------+         +-------------+
              v                                     v
   +------------------------+         +------------------------+
   |  TOKEN EFFICIENCY      |         |  8-JUDGE EVALUATION    |
   |  ENGINE                |         |  ENGINE                |
   |                        |         |                        |
   |  5 Statistical         |         |  8 LLM-Powered         |
   |  Detectors             |         |  Conversational        |
   |                        |         |  Judges                |
   |  Reads: span meta,     |         |  Reads: full message   |
   |  token counts,         |         |  transcripts, tool     |
   |  model names,          |         |  call payloads,        |
   |  prompt hashes         |         |  agent outputs         |
   +----------+-------------+         +----------+-------------+
              |                                     |
              v                                     v
   +------------------------+         +------------------------+
   |  FINDING:              |         |  FINDING:              |
   |  REDUNDANT_CALLS       |         |  PII_LEAK_DEFECT       |
   |                        |         |                        |
   |  Component:            |         |  Component:            |
   |  intake_and_classify   |         |  customer_resolution   |
   |                        |         |                        |
   |  Fix: CODE_LOGIC_FIX   |         |  Fix: PROMPT_FIX       |
   |  (Python code diff)    |         |  (Agent instructions)  |
   +----------+-------------+         +----------+-------------+
              |                                     |
              +-------------+-------------+---------+
                            |
                            v
                  +------------------------+
                  |   AUTO-FIX STUDIO      |
                  |                        |
                  |  Card 0: Token Fix     |
                  |  Card 1: Judge Fix     |
                  |                        |
                  |  Both visible,         |
                  |  both actionable       |
                  +------------------------+
```

---

## Bottom Line

The token efficiency engine and the judge evaluation engine are **two different lenses on the same trace**:

- **Token Engine** answers: *"Are we spending tokens wisely?"* — Finds: No, `intake_and_classify` is making redundant calls.
- **Judge Engine** answers: *"Are the agents behaving correctly?"* — Finds: No, `customer_resolution` is leaking PII.

Neither is "more correct." Both are real issues. The token fix reduces cost. The judge fix prevents a compliance violation. Apply both.
