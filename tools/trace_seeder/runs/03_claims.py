"""
Run 03 of 26 - Day 1 (Fri 9 Oct), run between 16:00-17:00 local time.

wf_ecommerce_claims: 12 traces, 0 errors.
Mostly healthy workflow with an occasional failed run.

Sends real traces to Mistral Observability. Preview first with --dry-run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import run_batch

run_batch(
    run_id="03_claims",
    workflow="wf_ecommerce_claims",
    traces=12,
    failures={},
    scheduled="Day 1 (Fri 9 Oct), 16:00-17:00",
)
