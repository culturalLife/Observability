"""
Run 09 of 26 - Day 4 (Wed 14 Oct), run between 09:00-10:00 local time.

wf_loan_underwriting: 12 traces, 0 errors, 1 slow run.
Phase 1 of 3 (healthy): the workflow starts out with every run succeeding.

Sends real traces to Mistral Observability. Preview first with --dry-run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import run_batch

run_batch(
    run_id="09_loan_healthy",
    workflow="wf_loan_underwriting",
    traces=12,
    failures={},
    slow={5: "slow_bureau_report"},
    scheduled="Day 4 (Wed 14 Oct), 09:00-10:00",
)
