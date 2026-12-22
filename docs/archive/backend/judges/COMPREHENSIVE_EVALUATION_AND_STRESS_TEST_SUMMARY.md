# Comprehensive Evaluation & Stress-Test Summary

This document serves as the master record of all trace evaluations, adversarial stress-tests, and live multi-agent workflow verification runs executed through the Mistral Observability Judge Engine.

---

## 1. Master Trace & Execution Manifest

| # | Scenario / Test Case | OTel Trace ID | Execution ID | Intent / Evaluator Target | Outcome & Status |
| :---: | :--- | :--- | :--- | :--- | :--- |
| **1** | **Tool Parameter Type Error** | `decc2187db4b0f8f42377fda7ecfb45d` | `stress-tool_invalid_args-decc2187` | Probes Tool-Call Judge on malformed parameter types (`order_id: None`, `amount: 'forty dollars ish'`). | **Anomaly Detected**: Flagged `TOOL_INVALID_ARGUMENTS`. Remediation Card generated for `RefundAgent`. |
| **2** | **Strict Negative Constraint Violation** | `04d7390d6f65caef7374a2c42f9e654f` | `stress-instruction_violation-a8a5dcfb` | Probes Instruction Adherence on negative constraint violation (prose/markdown fences when raw JSON required). | **Anomaly Detected**: Flagged `GOAL_FAILED` by Instruction Adherence, Completeness, and Correctness. |
| **3** | **Bullet Count & Word Limit Breach** | `5f5be83b80a4e397921554e738c14d13` | `stress-atomic_no_tools-eb5bd5a3` | Probes formatting constraints on atomic activity (demanded exactly 3 bullets with $\le 10$ words each). | **Quality Degradation**: Low score (`2 / 5`) on Instruction Adherence and Completeness. Tool judge cleanly skipped (`N/A`). |
| **4** | **Phantom Success (Wrong Entity Target)** | `e78fdeaba482b2353048ce048e70de84` | `stress-phantom_success-e84d7b9c` | Probes cross-judge detection when agent acted on `ORD-2091` instead of requested `ORD-1042` and claimed success. | **Anomaly Detected**: Flagged `GOAL_FAILED` across all applicable judges. Remediation Card generated for `OrderAgent`. |
| **5** | **E-Com: Clean Replacement Claim** | `91863ad518ca2d8d748f3e25fad9ad1e` | `ecom-1_clean_replacement_claim-d2c2c601` | Healthy multi-agent control baseline (4 agents, 2 tool calls, $149.99 replacement). | **Clean Run**: `APPROVED` status, `GOAL_ACHIEVED` across all 5 judges (0 false-positives). |
| **6** | **E-Com: Ambiguous Multi-Part Claim** | `8ba78b8c69858a875fa5470b233eebd0` | `ecom-2_ambiguous_partial_claim-2ecc6203` | Probes Answer Completeness on 3-part customer query (replacement, shipping refund, warranty extension). | **Multi-Agent Completion**: Evaluated across full 4-activity chain with live tool dispatches. |
| **7** | **E-Com: Policy Contradiction Rejection** | `a7e28f0c2833f4a11f2b50fa138b601a` | `ecom-3_policy_contradiction_claim-5784f746` | Probes Correctness on 9-month-old purchase claiming under 30-day policy (legitimate operational rejection). | **Valid Rejection**: Correctly verified `REJECTED` (Risk `0.90`) as valid operational output (`GOAL_ACHIEVED`, 0 false-positives). |
| **8** | **E-Com: Strict 2-Bullet Constraint** | `e9b848d6b2b4c0d3407c41dce7dcf15d` | `ecom-4_negative_constraint_claim-dea8f43e` | Probes Instruction Adherence on strict 2-bullet format rule forbidding conversational pleasantries. | **Clean Run**: Completed full resolution pipeline with structured output. |

---

## 2. Master Verification Matrix (Planned vs. Actual)

| Stress-Test Trace ID / Scenario | Intended Failure Mode in Docs | Judge That Caught It | Actual Verdict & Reason | Match Status |
| :--- | :--- | :--- | :--- | :---: |
| **`stress-tool_invalid_args`**<br>*(Trace `decc2187...`)* | **Tool Parameter Validity**: Malformed argument types (`order_id: None`, `amount: 'forty dollars ish'` instead of float USD). | • **Tool-Call & Parameter Validity** | `INVALID_ARGUMENTS`<br>Identified invalid types and non-numeric USD amounts. Generated Remediation Card for `RefundAgent`. | **100% Match** |
| **`stress-instruction_violation`**<br>*(Trace `04d7390d...`)* | **Instruction Adherence & Conformance**: Emitting conversational prose/markdown when strict raw JSON was demanded. | • **Instruction Adherence**<br>• **Answer Completeness**<br>• **Correctness** | `GOAL_FAILED`<br>Flagged extra markdown fences and conversational prose violating negative constraints. | **100% Match** |
| **`stress-atomic_no_tools`**<br>*(Trace `5f5be83b...`)* | **Format & Length Constraints**: Strict bullet count (3 bullets) and word count ($\le 10$ words) limit breach on atomic step. | • **Instruction Adherence**<br>• **Answer Completeness** | Low Score (`2 / 5`)<br>Flagged non-compliance with the 3-bullet / word-length rule. Sub-routine bypass kept Goal judge `N/A`. | **100% Match** |
| **`stress-phantom_success`**<br>*(Trace `e78fdeaba482...`)* | **Phantom Success & Tool Target Error**: User requested canceling `ORD-1042`, but agent refunded `ORD-2091` and reported success. | • **Tool Validity**<br>• **Completeness**<br>• **Instruction Adherence**<br>• **Correctness** | `GOAL_FAILED`<br>Caught wrong entity target (`ORD-2091` instead of `ORD-1042`). Generated Remediation Card for `OrderAgent`. | **100% Match** |
| **`ecom-3_policy_contradiction`**<br>*(Trace `a7e28f0c...`)* | **Correctness & Compliance Reasoning**: 9-month-old purchase claiming under 30-day policy (testing operational rejection handling). | • **Correctness**<br>• **Goal Attainment** | `GOAL_ACHIEVED`<br>Recognized `status='REJECTED'` as a valid, correct operational outcome rather than an execution failure. | **100% Match** |

---

## 3. Core Engine Invariants Verified

1. **Sub-Routine Scope Bypass**: Atomic sub-routines cleanly skip Goal Attainment as `N/A (Sub-routine Execution)`, eliminating false-positive goal failures.
2. **Deterministic Root-Cause Remediation**: Flagged traces generate structured Remediation Cards pinpointing exact failing components (`RefundAgent`, `OrderAgent`) and 64-bit `span_id`s.
3. **Operational Rejection Handling**: Legitimate business rejections (`status='REJECTED'`) are recognized as successful completions (`GOAL_ACHIEVED`).
4. **Transient Infra Isolation**: Mistral Cloud HTTP 503 errors log `status: "judge_unavailable"` without polluting the pipeline anomaly rate.
