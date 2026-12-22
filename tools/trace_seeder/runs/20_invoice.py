"""
Run 20 of 26 - Day 8 (Tue 20 Oct), run between 12:30-13:30 local time.

wf_invoice_reconciliation: 10 traces, 0 errors, 1 slow run.
Clean workflow: every run succeeds.

Sends real traces to Mistral Observability. Preview first with --dry-run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import run_batch

run_batch(
    run_id="20_invoice",
    workflow="wf_invoice_reconciliation",
    traces=10,
    failures={},
    slow={8: "slow_ocr"},
    scheduled="Day 8 (Tue 20 Oct), 12:30-13:30",
)
