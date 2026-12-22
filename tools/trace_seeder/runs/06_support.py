"""
Run 06 of 26 - Day 3 (Tue 13 Oct), run between 10:30-11:30 local time.

wf_customer_support_triage: 12 traces, 0 errors.
Clean workflow: every run succeeds.

Sends real traces to Mistral Observability. Preview first with --dry-run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import run_batch

run_batch(
    run_id="06_support",
    workflow="wf_customer_support_triage",
    traces=12,
    failures={},
    scheduled="Day 3 (Tue 13 Oct), 10:30-11:30",
)
