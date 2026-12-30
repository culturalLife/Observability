"""
app/core/config.py
------------------
Central settings loaded from environment variables / .env file.

All fields have safe defaults so the app starts without a complete .env,
but will raise a clear error on the first API call that needs a missing key.

Settings are module-level constants.

Usage:
    from app.core.config import MISTRAL_API_KEY
"""

from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv

# Resolve .env location: always backend/.env — one level above app/
_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent  # backend/
load_dotenv(_BACKEND_DIR / ".env", override=True)

# Disable mistralai-agents SDK datalake telemetry/analytics export by default
# when processing customer traces (operators may explicitly override via env).
os.environ.setdefault("AGENTS_SDK_TELEMETRY_ENABLED", "false")


def _clean(val: str | None, default: str = "") -> str:
    """Strip inline comments and surrounding quotes from .env values.

    Handles values like:
      KEY=value          → 'value'
      KEY='value'        → 'value'
      KEY="value"        → 'value'
      KEY=value # comment → 'value'
    """
    if not val:
        return default
    return val.split("#")[0].strip().strip("'\"")


def _list(val: str | None, default: list[str] | None = None) -> list[str]:
    """Parse comma-separated env var into a list of non-empty stripped strings."""
    if not val:
        return default or []
    return [x.strip() for x in val.split(",") if x.strip()]


# ── Mistral API ───────────────────────────────────────────────────────────────
MISTRAL_API_KEY: str = _clean(os.getenv("MISTRAL_API_KEY"))
MISTRAL_BASE_URL: str = _clean(os.getenv("MISTRAL_BASE_URL"), "https://api.f418c72b5f65.dc.mistral.ai")
MISTRAL_SANDBOX_API_KEY: str = _clean(os.getenv("MISTRAL_SANDBOX_API_KEY"))
MISTRAL_SANDBOX_BASE_URL: str = _clean(os.getenv("MISTRAL_SANDBOX_BASE_URL"), "https://api.mistral.ai/v1")
MISTRAL_SERVERLESS_API_KEY: str = _clean(os.getenv("MISTRAL_SERVERLESS_API_KEY"))
VIBE_MODEL: str = _clean(os.getenv("VIBE_MODEL"), "mistral-large-4-0-8-fp4")
VIBE_API_BASE: str = _clean(os.getenv("VIBE_API_BASE"), "https://api.mistral.ai/v1")
# Shared Mistral rate limiter and retry settings (app/integrations/mistral/rate_limiter.py)
MISTRAL_MAX_CONCURRENCY: int = max(1, int(os.getenv("MISTRAL_MAX_CONCURRENCY", "5")))
MISTRAL_MAX_RETRIES: int = max(0, int(os.getenv("MISTRAL_MAX_RETRIES", "3")))
MISTRAL_MAX_WAIT_S: float = max(0.0, float(os.getenv("MISTRAL_MAX_WAIT_S", "30")))

# ── Server ────────────────────────────────────────────────────────────────────
BACKEND_PORT: int = int(os.getenv("BACKEND_PORT", "8001"))

# ── Sign-in (app/auth) ────────────────────────────────────────────────────────
# Used once, to create the administrator when there is none. The password is read without
# _clean(): it can contain '#'. Put it in quotes in .env then.
ADMIN_EMAIL: str = _clean(os.getenv("ADMIN_EMAIL"))
ADMIN_PASSWORD: str = os.getenv("ADMIN_PASSWORD", "")
AUTH_DATABASE_URL: str = os.getenv("AUTH_DATABASE_URL") or f"sqlite:///{(_BACKEND_DIR / 'data' / 'auth.db').as_posix()}"
# A session ends after this many hours without a request, and always after this many days.
AUTH_SESSION_IDLE_HOURS: int = max(1, int(os.getenv("AUTH_SESSION_IDLE_HOURS", "12")))
AUTH_SESSION_MAX_DAYS: int = max(1, int(os.getenv("AUTH_SESSION_MAX_DAYS", "7")))
# Set to 1 when users open the app over HTTPS through a proxy: the cookie is then never sent over HTTP.
AUTH_COOKIE_SECURE: bool = _clean(os.getenv("AUTH_COOKIE_SECURE"), "0") in ("1", "true", "yes")

# ── CORS ─────────────────────────────────────────────────────────────────────
CORS_ORIGINS: list[str] = _list(
    os.getenv("CORS_ORIGINS"),
    default=[
        "http://localhost:3000",
        "http://localhost:5173",
        "http://localhost:8080",
        "http://127.0.0.1:8080",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:5173",
    ],
)

# ── Pipeline tuning ───────────────────────────────────────────────────────────
# Max traces per page — Mistral API hard-caps at 100, we clamp to be safe
TRACE_PAGE_SIZE: int = min(100, int(os.getenv("TRACE_PAGE_SIZE", "100")))
OVERVIEW_CACHE_TTL_S: int = int(os.getenv("OVERVIEW_CACHE_TTL_S", "60000"))
TRACES_LIST_SIZE: int = int(os.getenv("TRACES_LIST_SIZE", "50"))

MAX_TRACES: int = int(os.getenv("MAX_TRACES", "500"))

# ── GitOps & Auto-Fix ────────────────────────────────────────────────────────
# Prefer GITHUB_TOKEN (classic PAT with write scopes) over GITHUB_PAT (fine-grained, may lack write)
GITHUB_PAT: str = _clean(os.getenv("GITHUB_TOKEN")) or _clean(os.getenv("GITHUB_PAT"))
DEFAULT_GITHUB_REPO: str = _clean(os.getenv("DEFAULT_GITHUB_REPO", "culturalLife/fixAgentTesting"))
AUTOFIX_BATCH_SIZE: int = int(os.getenv("AUTOFIX_BATCH_SIZE", "3"))

# ── Local Sandbox Verification ────────────────────────────────────────────────
# Path to local target repository for isolated worktree testing before PR creation
LOCAL_REPO_PATH: str = _clean(
    os.getenv("LOCAL_REPO_PATH", "C:/Users/Himanshu/Downloads/Document-Ai-branch-vm2/backend-v2/trial-workflow")
)

# ── Pytest verification engine (Route B) ──────────────────────────────────────
# Rounds the test-author agent gets to write a test that reproduces the trace's failure
AUTOFIX_MAX_TEST_ROUNDS: int = int(os.getenv("AUTOFIX_MAX_TEST_ROUNDS", "3"))
# Patch attempts by the fixer agent, each from the clean original file
AUTOFIX_MAX_FIX_ATTEMPTS: int = int(os.getenv("AUTOFIX_MAX_FIX_ATTEMPTS", "3"))
AUTOFIX_VIBE_TIMEOUT_S: int = int(os.getenv("AUTOFIX_VIBE_TIMEOUT_S", "500"))
AUTOFIX_VIBE_MAX_TURNS: int = int(os.getenv("AUTOFIX_VIBE_MAX_TURNS", "100"))
AUTOFIX_PYTEST_TIMEOUT_S: int = int(os.getenv("AUTOFIX_PYTEST_TIMEOUT_S", "120"))
# Largest patch (changed lines in the target file) accepted without failing the diff-size gate
AUTOFIX_MAX_DIFF_LINES: int = int(os.getenv("AUTOFIX_MAX_DIFF_LINES", "150"))
# Optional: the target repo's Python interpreter (default: its .venv, else `uv run`, else this one)
AUTOFIX_TARGET_PYTHON: str = _clean(os.getenv("AUTOFIX_TARGET_PYTHON"))
# Optional: Vibe CLI override (a path; a .py file is run with this interpreter — used by tests)
AUTOFIX_VIBE_BIN: str = _clean(os.getenv("AUTOFIX_VIBE_BIN"))
# One plain-language LLM summary of the test results for the PR body (falls back to text)
AUTOFIX_LLM_SUMMARY: bool = _clean(os.getenv("AUTOFIX_LLM_SUMMARY"), "1") not in ("0", "false", "no")
# Verification runs (tests, patch, logs) are kept here until applied; oldest pruned past the limit
AUTOFIX_RUNS_DIR: str = _clean(os.getenv("AUTOFIX_RUNS_DIR")) or str(_BACKEND_DIR / "data" / "autofix_runs")
AUTOFIX_KEEP_RUNS: int = int(os.getenv("AUTOFIX_KEEP_RUNS", "100"))
# Check remote dev base_sha256 before Vibe starts (skipped cleanly when PAT/repo is unset or offline)
AUTOFIX_CHECK_REMOTE_BASE: bool = _clean(os.getenv("AUTOFIX_CHECK_REMOTE_BASE"), "1") not in ("0", "false", "no")
# Maximum {file, function} symbols allowed when allow_multi_target=True
AUTOFIX_MAX_ALLOWED_TARGETS: int = int(os.getenv("AUTOFIX_MAX_ALLOWED_TARGETS", "4"))
# Fail the type_check gate on newly introduced mypy/pyright errors (pre-existing errors are ignored)
AUTOFIX_TYPE_CHECK_BLOCKING: bool = _clean(os.getenv("AUTOFIX_TYPE_CHECK_BLOCKING"), "1") not in ("0", "false", "no")
# Minutes to wait after a PR merges before its traces count: until the deploy finishes, production
# still runs the old code. Set it to at least your usual merge-to-deploy time.
AUTOFIX_PROD_WAIT_MINUTES: int = max(0, int(os.getenv("AUTOFIX_PROD_WAIT_MINUTES", "60")))
# Optional background post-merge verification interval in seconds (0 = disabled, use /check-prod)
AUTOFIX_PROD_WATCH_INTERVAL_S: int = int(os.getenv("AUTOFIX_PROD_WATCH_INTERVAL_S", "0"))
# Model selection for Route B (app/services/autofix/model_routing): off | shadow | on
AUTOFIX_ROUTING: str = _clean(os.getenv("AUTOFIX_ROUTING"), "shadow").lower()
# Optional override path for the Switchyard routing config TOML
AUTOFIX_ROUTING_ROUTES_PATH: str = _clean(os.getenv("AUTOFIX_ROUTING_ROUTES_PATH"))
# Real tool replay: longest time one tool call may take in the sandbox
AUTOFIX_TOOL_TIMEOUT_S: int = int(os.getenv("AUTOFIX_TOOL_TIMEOUT_S", "30"))
# ── Agent Instruction Evaluation (Route A: cloud agent fixes) ─────────────────
# Candidate instructions are scored on a metric matrix before they reach the live agent.
AGENT_EVAL_MAX_CASES: int = int(os.getenv("AGENT_EVAL_MAX_CASES", "12"))
AGENT_EVAL_HISTORICAL_CASES: int = int(os.getenv("AGENT_EVAL_HISTORICAL_CASES", "8"))
AGENT_EVAL_SYNTHETIC_CASES: int = int(os.getenv("AGENT_EVAL_SYNTHETIC_CASES", "6"))
AGENT_EVAL_FAILING_RUNS: int = int(os.getenv("AGENT_EVAL_FAILING_RUNS", "3"))
# Winner must beat the original's weighted score by this fraction to be recommended without review
AGENT_EVAL_AUTO_APPLY_MARGIN: float = float(os.getenv("AGENT_EVAL_AUTO_APPLY_MARGIN", "0.10"))
# Largest drop any single metric may show vs the original for an unflagged recommendation
AGENT_EVAL_MAX_METRIC_DROP: float = float(os.getenv("AGENT_EVAL_MAX_METRIC_DROP", "0.15"))
AGENT_EVAL_JUDGE_MODEL: str = _clean(os.getenv("AGENT_EVAL_JUDGE_MODEL"), "mistral-medium-latest")
AGENT_EVAL_CANDIDATE_MODEL: str = _clean(os.getenv("AGENT_EVAL_CANDIDATE_MODEL"), "mistral-medium-latest")
# "combined": one rubric call scores every LLM metric of a run; "per_judge": one call per metric
AGENT_EVAL_JUDGE_MODE: str = _clean(os.getenv("AGENT_EVAL_JUDGE_MODE"), "combined").lower()
AGENT_EVAL_MAX_CONCURRENCY: int = int(os.getenv("AGENT_EVAL_MAX_CONCURRENCY", "4"))
# JSON object of metric key -> raw weight, overriding the defaults in agent_instruction_eval/metrics.py
AGENT_EVAL_WEIGHTS: str = os.getenv("AGENT_EVAL_WEIGHTS", "")
AGENT_EVAL_DEFAULT_GROUPS: list[str] = _list(os.getenv("AGENT_EVAL_DEFAULT_GROUPS"), default=["quality"])
# DSPy (GEPA) budget in agent runs. Each round costs about 6 runs (+ the validation set when a
# rewrite is kept), so 60 is roughly 5-9 teacher rounds.
AGENT_DSPY_MAX_METRIC_CALLS: int = int(os.getenv("AGENT_DSPY_MAX_METRIC_CALLS", "60"))


