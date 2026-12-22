"""
Run 15 of 26 - Day 6 (Fri 16 Oct), run between 13:00-14:00 local time.

wf_kyc_onboarding: 12 traces, 0 errors.
Phase 3 of 3 (recovered): every run succeeds.

Sends real traces to Mistral Observability. Preview first with --dry-run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import run_batch

run_batch(
    run_id="15_kyc_recovered",
    workflow="wf_kyc_onboarding",
    traces=12,
    failures={},
    scheduled="Day 6 (Fri 16 Oct), 13:00-14:00",
)
