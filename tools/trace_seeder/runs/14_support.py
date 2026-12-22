"""
Run 14 of 26 - Day 6 (Fri 16 Oct), run between 09:30-10:30 local time.

wf_customer_support_triage: 11 traces, 0 errors, 1 slow run.
Clean workflow: every run succeeds.

Sends real traces to Mistral Observability. Preview first with --dry-run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import run_batch

run_batch(
    run_id="14_support",
    workflow="wf_customer_support_triage",
    traces=11,
    failures={},
    slow={9: "slow_generation"},
    scheduled="Day 6 (Fri 16 Oct), 09:30-10:30",
)
