"""
Run 02 of 26 - Day 1 (Fri 9 Oct), run between 13:00-14:00 local time.

wf_kyc_onboarding: 8 traces, 4 errors.
Phase 1 of 3 (broken): the workflow starts out failing on schema validation.

Sends real traces to Mistral Observability. Preview first with --dry-run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import run_batch

run_batch(
    run_id="02_kyc_broken",
    workflow="wf_kyc_onboarding",
    traces=8,
    failures={1: "schema_validation", 2: "schema_validation", 3: "schema_validation", 5: "schema_validation"},
    scheduled="Day 1 (Fri 9 Oct), 13:00-14:00",
)
