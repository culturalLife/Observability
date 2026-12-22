"""
Run 23 of 26 - Day 9 (Wed 21 Oct), run between 14:00-15:00 local time.

wf_loan_underwriting: 24 traces, 21 errors.
Phase 3 of 3 (broken): after three early healthy runs, every run fails.

Sends real traces to Mistral Observability. Preview first with --dry-run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import run_batch

run_batch(
    run_id="23_loan_broken",
    workflow="wf_loan_underwriting",
    traces=24,
    failures={
        3: "agent_loop_limit",
        5: "rate_limit_exhausted",
        6: "context_overflow",
        7: "agent_loop_limit",
        8: "rate_limit_exhausted",
        9: "agent_loop_limit",
        10: "agent_loop_limit",
        11: "rate_limit_exhausted",
        12: "agent_loop_limit",
        13: "agent_loop_limit",
        14: "context_overflow",
        15: "context_overflow",
        16: "agent_loop_limit",
        17: "context_overflow",
        18: "rate_limit_exhausted",
        19: "rate_limit_exhausted",
        20: "agent_loop_limit",
        21: "context_overflow",
        22: "agent_loop_limit",
        23: "context_overflow",
        24: "agent_loop_limit",
    },
    scheduled="Day 9 (Wed 21 Oct), 14:00-15:00",
)
