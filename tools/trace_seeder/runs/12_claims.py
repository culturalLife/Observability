"""
Run 12 of 26 - Day 5 (Thu 15 Oct), run between 11:00-12:00 local time.

wf_ecommerce_claims: 19 traces, 5 errors, 1 slow run.
Workflow with recurring tool and API failures mixed into healthy runs.

Sends real traces to Mistral Observability. Preview first with --dry-run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import run_batch

run_batch(
    run_id="12_claims",
    workflow="wf_ecommerce_claims",
    traces=19,
    failures={
        1: "invalid_tool_arguments",
        7: "invalid_tool_arguments",
        15: "payment_api_unavailable",
        16: "tool_timeout",
        18: "tool_timeout",
    },
    slow={6: "slow_inventory_lookup"},
    scheduled="Day 5 (Thu 15 Oct), 11:00-12:00",
)
