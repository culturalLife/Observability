"""
Run 01 of 26 - Day 1 (Fri 9 Oct), run between 10:00-11:00 local time.

wf_customer_support_triage: 12 traces, 0 errors.
Clean workflow: every run succeeds.

Sends real traces to Mistral Observability. Preview first with --dry-run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import run_batch

run_batch(
    run_id="01_support",
    workflow="wf_customer_support_triage",
    traces=12,
    failures={},
    scheduled="Day 1 (Fri 9 Oct), 10:00-11:00",
)
