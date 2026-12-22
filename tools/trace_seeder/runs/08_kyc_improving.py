"""
Run 08 of 26 - Day 3 (Tue 13 Oct), run between 16:30-17:30 local time.

wf_kyc_onboarding: 16 traces, 6 errors.
Phase 2 of 3 (improving): failures in the first half, healthy in the second.

Sends real traces to Mistral Observability. Preview first with --dry-run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import run_batch

run_batch(
    run_id="08_kyc_improving",
    workflow="wf_kyc_onboarding",
    traces=16,
    failures={
        1: "schema_validation",
        2: "schema_validation",
        3: "sanctions_api_auth",
        4: "schema_validation",
        6: "schema_validation",
        8: "sanctions_api_auth",
    },
    scheduled="Day 3 (Tue 13 Oct), 16:30-17:30",
)
