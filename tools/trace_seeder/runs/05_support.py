"""
Run 05 of 26 - Day 2 (Mon 12 Oct), run between 15:00-16:00 local time.

wf_customer_support_triage: 11 traces, 0 errors.
Clean workflow: every run succeeds.

Sends real traces to Mistral Observability. Preview first with --dry-run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import run_batch

run_batch(
    run_id="05_support",
    workflow="wf_customer_support_triage",
    traces=11,
    failures={},
    scheduled="Day 2 (Mon 12 Oct), 15:00-16:00",
)
