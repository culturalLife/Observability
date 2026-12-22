"""
Run 13 of 26 - Day 5 (Thu 15 Oct), run between 14:30-15:30 local time.

wf_document_extraction: 22 traces, 20 errors.
Almost-all-errors workflow: 20 of the 22 runs fail.

Sends real traces to Mistral Observability. Preview first with --dry-run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import run_batch

run_batch(
    run_id="13_docext_failing",
    workflow="wf_document_extraction",
    traces=22,
    failures={
        1: "ocr_tool_failure",
        2: "ocr_tool_failure",
        3: "ocr_tool_failure",
        4: "ocr_tool_failure",
        5: "truncated_output",
        6: "ocr_tool_failure",
        8: "handoff_state_lost",
        9: "handoff_state_lost",
        10: "truncated_output",
        11: "truncated_output",
        12: "truncated_output",
        13: "truncated_output",
        14: "ocr_tool_failure",
        16: "handoff_state_lost",
        17: "handoff_state_lost",
        18: "handoff_state_lost",
        19: "handoff_state_lost",
        20: "truncated_output",
        21: "ocr_tool_failure",
        22: "ocr_tool_failure",
    },
    scheduled="Day 5 (Thu 15 Oct), 14:30-15:30",
)
