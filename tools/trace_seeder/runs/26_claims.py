"""
Run 26 of 26 - Day 10 (Thu 22 Oct), run between 16:00-17:00 local time.

wf_ecommerce_claims: 19 traces, 6 errors.
Workflow with recurring tool and API failures mixed into healthy runs.

Sends real traces to Mistral Observability. Preview first with --dry-run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import run_batch

run_batch(
    run_id="26_claims",
    workflow="wf_ecommerce_claims",
    traces=19,
    failures={
        1: "tool_timeout",
        4: "payment_api_unavailable",
        8: "tool_timeout",
        11: "invalid_tool_arguments",
        15: "invalid_tool_arguments",
        18: "payment_api_unavailable",
    },
    scheduled="Day 10 (Thu 22 Oct), 16:00-17:00",
)
