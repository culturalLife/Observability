"""
app/services/autofix/verification
---------------------------------
Pytest verification engine for Auto-Fix code fixes (Route B). See engine.py for the flow:
trace replay → reproduction test (calibrated against the trace's failure) → frozen tests →
fixer → deterministic gates → stored run. Verification never commits.
"""

from .engine import VerifyRequest, run_verification
from .replay import build_replay_bundle, replay_summary
from .runs import load_run
from .verdict import LEVEL_FAILED, LEVEL_REPRODUCED, LEVEL_UNVERIFIED

__all__ = [
    "VerifyRequest",
    "run_verification",
    "build_replay_bundle",
    "replay_summary",
    "load_run",
    "LEVEL_REPRODUCED",
    "LEVEL_UNVERIFIED",
    "LEVEL_FAILED",
]
