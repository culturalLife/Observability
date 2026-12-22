"""
Run 11 of 26 - Day 4 (Wed 14 Oct), run between 15:30-16:30 local time.

wf_invoice_reconciliation: 10 traces, 0 errors, 1 slow run.
Clean workflow: every run succeeds.

Sends real traces to Mistral Observability. Preview first with --dry-run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import run_batch

run_batch(
    run_id="11_invoice",
    workflow="wf_invoice_reconciliation",
    traces=10,
    failures={},
    slow={7: "slow_ocr"},
    scheduled="Day 4 (Wed 14 Oct), 15:30-16:30",
)
