"""
Run 07 of 26 - Day 3 (Tue 13 Oct), run between 12:30-13:30 local time.

wf_ecommerce_claims: 19 traces, 6 errors, 1 slow run.
Workflow with recurring tool and API failures mixed into healthy runs.

Sends real traces to Mistral Observability. Preview first with --dry-run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import run_batch

run_batch(
    run_id="07_claims",
    workflow="wf_ecommerce_claims",
    traces=19,
    failures={
        1: "payment_api_unavailable",
        2: "invalid_tool_arguments",
        3: "payment_api_unavailable",
        5: "tool_timeout",
        7: "tool_timeout",
        9: "tool_timeout",
    },
    slow={10: "slow_inventory_lookup"},
    scheduled="Day 3 (Tue 13 Oct), 12:30-13:30",
)
