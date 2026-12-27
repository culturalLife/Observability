"""
app/services/autofix/verification/prompts.py
--------------------------------------------
Prompts for the two Vibe roles of the pytest engine.

  test author   writes tests/autofix/test_<slug>.py: one or more @autofix_repro tests that
                fail on the current code the way production failed, plus @autofix_context
                tests that pin behaviour the fix must keep.
  fixer         edits only the target function until the frozen tests pass.

Prompts stay short (they are passed on the command line); the full context is written to
.autofix/brief.md in the sandbox and the agent is told to read it first. The first lines
are machine-readable (AUTOFIX_ROLE: …) so tooling and test doubles can parse them.
"""

from __future__ import annotations

import json
import platform
from typing import Any, Dict, List, Optional

LATENCY_PLAYBOOK: Dict[str, str] = {
    "SEQUENTIAL_IO_WATERFALL": "independent I/O calls run one after another. Use concurrency_probe: pass probe.async_fn(...) "
                               "as the I/O dependency and assert probe.max_in_flight > 1 (calls overlap).",
    "FANOUT_STRAGGLER_DELAY": "one slow branch gates everything. Give one fake a long delay (probe.async_fn(delay=0.5)) and "
                              "assert the function returns within a bound (e.g. < 0.3s) with a fallback for the slow branch.",
    "CASCADING_HANDOFF_DELAY": "a step waits for the full upstream result. Assert downstream work starts before upstream "
                               "finishes (probe.timeline) or that chunks are processed concurrently (max_in_flight > 1).",
    "BLOCKING_TOOL_STALL": "a tool/I-O call has no timeout. Make the fake sleep past the SLA and assert the function "
                           "returns (fallback or error result) within the bound, or that a timeout argument is passed.",
    "RETRY_STORM_BACKOFF": "unbounded retries. Make the fake always fail and assert call_count <= the retry cap "
                           "(and that backoff/circuit-breaking is applied).",
    "UNCACHED_REPEATED_IO": "the same idempotent lookup is repeated. Call twice with the same input and assert the fake "
                            "I/O ran once.",
    "UNCONSTRAINED_GEN_DRAG": "LLM output is unbounded. Assert the LLM call passes max_tokens (recorded_llm(...).calls[i]"
                              "['max_tokens'] set and reasonable) and/or a response_format.",
    "TOKEN_BLOAT_LATENCY": "an oversized prompt is sent. Assert recorded_llm(...).prompt_chars() stays under a budget "
                           "derived from the root cause.",
    "HEAVY_VISION_PAYLOAD_IO": "an oversized payload is sent. Assert the size of the payload handed to the fake client "
                               "stays under the budget.",
    "LOOP_THRASH_HANDOFF": "agents hand off back and forth. Make fakes always hand back and assert the number of "
                           "handoffs/LLM calls stays <= the cap.",
    "MODEL_OVERSIZING_LLM_DELAY": "an oversized model is used for a simple step. Assert the model passed to the LLM call.",
}


def _shell_rules() -> str:
    if platform.system() == "Windows":
        return ("You run on Windows with Git Bash: use forward slashes in paths and quote them, "
                "e.g. grep -n \"x\" \"src/pkg/file.py\".")
    return "Quote file paths in shell commands."


def _header(role: str, **fields: Any) -> str:
    lines = [f"AUTOFIX_ROLE: {role}"]
    lines += [f"AUTOFIX_{k.upper()}: {v}" for k, v in fields.items() if v is not None]
    return "\n".join(lines)


def latency_guidance(latency_type: Optional[str]) -> str:
    if not latency_type:
        return ""
    hint = LATENCY_PLAYBOOK.get(str(latency_type).upper())
    if not hint:
        return f"Latency defect ({latency_type}): assert on behaviour (call counts, overlap, arguments), never on raw wall time."
    return f"Latency defect {latency_type}: {hint} Never assert raw wall-clock times of real work."


def build_brief(
    *,
    kind: str,
    failing_component: str,
    target_file: str,
    function_name: str,
    module_path: str,
    root_cause: str,
    actionable_fix: str,
    fixture_name: str,
    replay_summary: Dict[str, Any],
    expected: Dict[str, Any],
    pytest_cmd: str,
    allowed_targets: Optional[List[Dict[str, str]]] = None,
) -> str:
    """Full context for both roles, written to .autofix/brief.md."""
    exc_line = replay_summary.get("exception") or "none recorded"
    loc = replay_summary.get("exception_location") or {}
    parts = [
        "# Auto-Fix brief",
        "",
        "## Defect",
        f"- Failing component (span): `{failing_component}`",
        f"- Target: `{module_path}.{function_name}` in `{target_file}`",
        f"- Kind: **{kind}**" + (f" (latency type {expected.get('latency_type')})" if expected.get("latency_type") else ""),
        f"- Production exception: {exc_line}" + (f" at {loc.get('file')}:{loc.get('line')} in {loc.get('function')}" if loc else ""),
    ]
    if allowed_targets and len(allowed_targets) > 1:
        parts.append("- Allowlisted targets for this fix:")
        for t in allowed_targets:
            parts.append(f"  - `{t['file']}` → `{t['function']}`")
    parts += [
        "",
        "## Diagnosis",
        root_cause.strip() or "(none)",
        "",
        "## Recommended fix",
        actionable_fix.strip() or "(none given — derive it from the diagnosis)",
        "",
        "## Recorded production data",
        f"`tests/autofix/fixtures/{fixture_name}.json` holds the failing span's inputs, every LLM call under it "
        "(input/output messages, model, max_tokens) in call order, tool calls (arguments/results), the exception "
        "and child timings. Personal data is masked. Load it in a test with the `load_replay` fixture.",
        "",
        "```json",
        json.dumps(replay_summary, indent=2, ensure_ascii=False, default=str)[:4000],
        "```",
        "",
        "## Test fixtures available (tests/autofix/conftest.py)",
        "- `load_replay(name)` → the recorded data above.",
        "- `recorded_llm(bundle_or_outputs, strict=False)` → fake Mistral/OpenAI client answering with the recorded "
        "LLM outputs in order (`client.chat.complete` / `complete_async`, `chat.parse` → `.message.parsed`, "
        "`chat.stream` → events with `.data.choices[0].delta.content`, `chat.completions.create`, "
        "`beta.conversations.start` / `append` → `.outputs[0].content`); "
        "`.calls` holds every call's kwargs, `.prompt_chars(i)` the prompt size.",
        "- `scripted_agent_model(bundle_or_outputs)` → for code built on `from mistralai import agents`: "
        "`state = await agent.override(model=model).run(...)`, then `model.assert_consumed()`.",
        "- `fake_tracer` → tracer accepting any span calls.",
        "- `concurrency_probe(delay)` → fake async/sync I/O recording `max_in_flight`, `call_count`, `timeline`.",
        "- Outbound network is blocked: every external client must be faked or monkeypatched.",
        "",
        "## Running the tests",
        f"`{pytest_cmd} tests/autofix/ -q`",
    ]
    guidance = latency_guidance(expected.get("latency_type"))
    if guidance:
        parts += ["", "## Latency guidance", guidance]
    return "\n".join(parts) + "\n"


def author_prompt(
    *,
    test_file: str,
    target_file: str,
    function_name: str,
    module_path: str,
    fixture_name: str,
    kind: str,
    expected: Dict[str, Any],
    round_number: int,
    feedback: str = "",
) -> str:
    if kind == "crash":
        repro_rule = (f"The @pytest.mark.autofix_repro test must make the current code raise "
                      f"`{expected.get('exc_type')}` from inside `{function_name}`, as in production. "
                      "Do NOT catch it with pytest.raises and do NOT assert on it: let it propagate so the test fails "
                      "now and passes once the code handles the case correctly. After the call, assert the correct "
                      "behaviour (e.g. a graceful result).")
    else:
        repro_rule = (f"The @pytest.mark.autofix_repro test must call `{function_name}` with the recorded inputs and "
                      "FAIL ON AN ASSERTION that states the correct behaviour (the code currently does the wrong thing). "
                      "It must not crash for another reason (imports, fixtures, wrong arguments).")
    feedback_block = ""
    if feedback:
        feedback_block = f"\nPREVIOUS ROUND {round_number - 1} WAS REJECTED. Fix the test file accordingly:\n{feedback[:6000]}\n"
    return f"""{_header("test_author", test_file=test_file, target_file=target_file, function=function_name, module=module_path, fixture=fixture_name, kind=kind, round=round_number)}

You are the TEST AUTHOR of an automated bug-fix pipeline. Read `.autofix/brief.md` first (diagnosis, recorded production data, available fixtures).

TASK: write the pytest file `{test_file}` that reproduces the production defect in `{module_path}.{function_name}`.

RULES
1. Write ONLY `{test_file}`. Do not modify any other file (not the code under test, not conftest.py, not fixtures). The code is NOT fixed yet; your tests run against the current, broken code.
2. Import the target through its module: `from {module_path} import {function_name.split('.')[0]}`. Call it with realistic inputs taken from the recorded data (`load_replay("{fixture_name}")`).
3. {repro_rule}
4. Add 1–2 @pytest.mark.autofix_context tests for behaviour that already works and must keep working (they must PASS now).
5. Fake every external dependency (LLM clients via `recorded_llm`, HTTP/DB/tools via monkeypatch or simple fakes). Network is blocked.
6. For async functions call them with `asyncio.run(...)` inside a normal (sync) test function.
7. Keep tests deterministic: no sleeps except via `concurrency_probe`, no random data, no wall-clock asserts on real work.
8. Run the file with the command from the brief and check: repro test FAILS for the production reason, context tests PASS. Then stop.
9. {_shell_rules()} Never run git.
{feedback_block}
When done, print a two-sentence summary and stop calling tools.
"""


def fixer_prompt(
    *,
    target_file: str,
    function_name: str,
    module_path: str,
    test_ids: List[str],
    pytest_cmd: str,
    attempt: int,
    reproduced: bool,
    feedback: str = "",
    allowed_targets: Optional[List[Dict[str, str]]] = None,
) -> str:
    tests_line = " ".join(test_ids) if test_ids else "tests/autofix/"
    proof = ("The listed tests reproduce the defect: they fail now and must pass after your fix."
             if reproduced else
             "No test could reproduce the defect; fix it from the diagnosis, keep every listed test passing, "
             "and keep the change minimal — a person will review it.")
    feedback_block = ""
    if feedback:
        feedback_block = (f"\nATTEMPT {attempt - 1} WAS REJECTED (the file has been reset to the original):\n"
                          f"{feedback[:6000]}\n")
    if allowed_targets and len(allowed_targets) > 1:
        target_list = ", ".join(f"`{t['file']}:{t['function']}`" for t in allowed_targets)
        task_line = f"TASK: fix the defect by editing only the allowlisted function bodies: {target_list}."
        scope_rule = (
            f"1. Edit ONLY these allowlisted targets (you may add imports at the top of those files): {target_list}. "
            "Do not create files. The tests under tests/autofix/ are read-only and must not be changed."
        )
    else:
        task_line = f"TASK: fix the defect by editing the body of `{function_name}` in `{target_file}`."
        scope_rule = (
            f"1. Edit ONLY `{target_file}`, and inside it only the body of `{function_name}` "
            "(you may add imports at the top). Do not create files. The tests under tests/autofix/ are read-only and must not be changed."
        )
    return f"""{_header("fixer", target_file=target_file, function=function_name, module=module_path, attempt=attempt)}

You are the FIXER of an automated bug-fix pipeline. Read `.autofix/brief.md` first (diagnosis, recommended fix, recorded production data).

{task_line}

RULES
{scope_rule}
2. Keep the signature exactly as is: same parameters, same order, same defaults, same async/sync. Keep decorators.
3. Fix the default execution path; do not hide the defect behind a new flag or a broad `except Exception: pass`.
4. {proof}
5. Verify with: `{pytest_cmd} {tests_line} -q`, and `python -m py_compile {target_file}`.
6. For large files, grep for `def {function_name.split('.')[-1]}` and read a window around it. {_shell_rules()} Never run git.
{feedback_block}
When the tests pass, print a two-sentence summary of the fix and stop calling tools.
"""
