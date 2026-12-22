"""
Run 04 of 26 - Day 2 (Mon 12 Oct), run between 09:30-10:30 local time.

wf_invoice_reconciliation: 11 traces, 0 errors.
Clean workflow: every run succeeds.

Sends real traces to Mistral Observability. Preview first with --dry-run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import run_batch

run_batch(
    run_id="04_invoice",
    workflow="wf_invoice_reconciliation",
    traces=11,
    failures={},
    scheduled="Day 2 (Mon 12 Oct), 09:30-10:30",
)
