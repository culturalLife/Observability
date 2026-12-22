"""
Run 25 of 26 - Day 10 (Thu 22 Oct), run between 13:00-14:00 local time.

wf_invoice_reconciliation: 10 traces, 0 errors, 1 slow run.
Clean workflow: every run succeeds.

Sends real traces to Mistral Observability. Preview first with --dry-run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import run_batch

run_batch(
    run_id="25_invoice",
    workflow="wf_invoice_reconciliation",
    traces=10,
    failures={},
    slow={4: "slow_ocr"},
    scheduled="Day 10 (Thu 22 Oct), 13:00-14:00",
)
