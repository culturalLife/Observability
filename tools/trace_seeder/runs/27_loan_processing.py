"""
Run 27 - loan-processing-workflow (Ejru5/ObservabilityTest, src/workflows/loan_workflow.py).

loan-processing-workflow: 12 traces, 5 errors.
The errors reproduce a real defect: when extract_bank_details returns amounts as
comma-grouped strings, generate_pdf_report crashes formatting them with ':,.2f'.

Sends real traces to Mistral Observability. Preview first with --dry-run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import run_batch

run_batch(
    run_id="27_loan_processing",
    workflow="loan-processing-workflow",
    traces=12,
    failures={2: "pdf_amount_format", 5: "pdf_amount_format", 7: "pdf_amount_format",
              10: "pdf_amount_format", 12: "pdf_amount_format"},
    scheduled="On demand, for Auto-Fix testing",
)
