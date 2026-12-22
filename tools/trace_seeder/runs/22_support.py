"""
Run 22 of 26 - Day 9 (Wed 21 Oct), run between 11:00-12:00 local time.

wf_customer_support_triage: 11 traces, 0 errors, 1 slow run.
Clean workflow: every run succeeds.

Sends real traces to Mistral Observability. Preview first with --dry-run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import run_batch

run_batch(
    run_id="22_support",
    workflow="wf_customer_support_triage",
    traces=11,
    failures={},
    slow={5: "slow_generation"},
    scheduled="Day 9 (Wed 21 Oct), 11:00-12:00",
)
