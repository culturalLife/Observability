"""
Run 17 of 26 - Day 7 (Mon 19 Oct), run between 10:00-11:00 local time.

wf_ecommerce_claims: 19 traces, 6 errors.
Workflow with recurring tool and API failures mixed into healthy runs.

Sends real traces to Mistral Observability. Preview first with --dry-run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import run_batch

run_batch(
    run_id="17_claims",
    workflow="wf_ecommerce_claims",
    traces=19,
    failures={
        1: "payment_api_unavailable",
        2: "invalid_tool_arguments",
        8: "payment_api_unavailable",
        14: "invalid_tool_arguments",
        15: "payment_api_unavailable",
        17: "tool_timeout",
    },
    scheduled="Day 7 (Mon 19 Oct), 10:00-11:00",
)
