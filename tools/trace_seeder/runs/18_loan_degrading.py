"""
Run 18 of 26 - Day 7 (Mon 19 Oct), run between 15:00-16:00 local time.

wf_loan_underwriting: 18 traces, 8 errors.
Phase 2 of 3 (degrading): healthy in the first half, failures build up in the second.

Sends real traces to Mistral Observability. Preview first with --dry-run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import run_batch

run_batch(
    run_id="18_loan_degrading",
    workflow="wf_loan_underwriting",
    traces=18,
    failures={
        9: "rate_limit_exhausted",
        11: "rate_limit_exhausted",
        13: "context_overflow",
        14: "rate_limit_exhausted",
        15: "rate_limit_exhausted",
        16: "context_overflow",
        17: "rate_limit_exhausted",
        18: "context_overflow",
    },
    scheduled="Day 7 (Mon 19 Oct), 15:00-16:00",
)
