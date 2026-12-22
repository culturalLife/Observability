"""
Run 21 of 26 - Day 8 (Tue 20 Oct), run between 16:30-17:30 local time.

wf_document_extraction: 22 traces, 20 errors.
Almost-all-errors workflow: 20 of the 22 runs fail.

Sends real traces to Mistral Observability. Preview first with --dry-run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import run_batch

run_batch(
    run_id="21_docext_failing",
    workflow="wf_document_extraction",
    traces=22,
    failures={
        1: "handoff_state_lost",
        2: "ocr_tool_failure",
        3: "handoff_state_lost",
        4: "truncated_output",
        6: "handoff_state_lost",
        7: "truncated_output",
        8: "ocr_tool_failure",
        9: "ocr_tool_failure",
        10: "handoff_state_lost",
        11: "truncated_output",
        12: "ocr_tool_failure",
        13: "truncated_output",
        14: "truncated_output",
        15: "truncated_output",
        16: "ocr_tool_failure",
        17: "handoff_state_lost",
        19: "ocr_tool_failure",
        20: "handoff_state_lost",
        21: "handoff_state_lost",
        22: "truncated_output",
    },
    scheduled="Day 8 (Tue 20 Oct), 16:30-17:30",
)
