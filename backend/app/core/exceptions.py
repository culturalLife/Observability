"""
app/core/exceptions.py
-----------------------
Custom exception hierarchy for the Mistral Observability backend.

Design rules:
  - Every exception carries a human-readable message and the location (module/function)
    where it originated.
  - HTTP error translation happens ONLY in the route layer — exceptions here are pure Python.
  - Add new exception classes as new integrations are added; never reuse a generic Exception
    from a lower layer in a higher one.

Hierarchy:
    MistralObsError (base)
    ├── MistralAPIError             → SDK call failed
    │   └── APIKeyMissingError      → MISTRAL_API_KEY not set
    ├── SparkError                  → PySpark issues
    │   ├── SparkInitError          → SparkSession failed to start
    │   └── SparkPipelineError      → aggregation pipeline failure
    └── WorkflowError               → workflow domain issues
        ├── ExecutionNotFoundError  → execution_id does not exist
        └── ProjectNotFoundError    → no workflow (project) with that name
"""

from __future__ import annotations


class MistralObsError(Exception):
    """Base exception for all backend errors."""

    def __init__(self, message: str, origin: str = "") -> None:
        self.message = message
        self.origin = origin
        super().__init__(f"[{origin}] {message}" if origin else message)


# ── Mistral API ───────────────────────────────────────────────────────────────

MISTRAL_BUSY_MESSAGE = "Mistral is busy. Try again later."


class MistralAPIError(MistralObsError):
    """Raised when a Mistral SDK call fails."""


class MistralRateLimitError(MistralAPIError):
    """Raised when Mistral stays rate-limited (HTTP 429) after retries or wait budget."""

    def __init__(
        self,
        message: str = MISTRAL_BUSY_MESSAGE,
        origin: str = "",
        retry_after_s: int | None = None,
    ) -> None:
        self.retry_after_s = retry_after_s
        super().__init__(message, origin=origin)


class APIKeyMissingError(MistralAPIError):
    """MISTRAL_API_KEY is not set."""

    def __init__(self, origin: str = "") -> None:
        super().__init__(
            "MISTRAL_API_KEY is not configured. "
            "Set it in backend/.env: MISTRAL_API_KEY=your_key",
            origin=origin,
        )


# ── PySpark ───────────────────────────────────────────────────────────────────

class SparkError(MistralObsError):
    """Base for all PySpark-related errors."""


class SparkInitError(SparkError):
    """SparkSession failed to initialise."""


class SparkPipelineError(SparkError):
    """PySpark aggregation pipeline encountered an error."""


# ── Workflow domain ───────────────────────────────────────────────────────────

class WorkflowError(MistralObsError):
    """Base for workflow-related errors."""


class ExecutionNotFoundError(WorkflowError):
    """The requested workflow execution_id does not exist."""

    def __init__(self, execution_id: str, origin: str = "") -> None:
        super().__init__(
            f"Workflow execution '{execution_id}' not found.",
            origin=origin,
        )
        self.execution_id = execution_id


class ProjectNotFoundError(WorkflowError):
    """No workflow definition or run exists for the requested project name."""

    def __init__(self, project_name: str, origin: str = "") -> None:
        super().__init__(f"Project '{project_name}' not found.", origin=origin)
        self.project_name = project_name


# ── Trace domain ──────────────────────────────────────────────────────────────

class TraceError(MistralObsError):
    """Base for trace-related errors."""


class TraceNotFoundError(TraceError):
    """The requested trace_id does not exist."""

    def __init__(self, trace_id: str, origin: str = "") -> None:
        super().__init__(f"Trace '{trace_id}' not found.", origin=origin)
        self.trace_id = trace_id


# ── Judge domain ──────────────────────────────────────────────────────────────

class JudgeError(MistralObsError):
    """Base for judge-related errors."""


class JudgeNotFoundError(JudgeError):
    """The requested judge_id does not exist."""

    def __init__(self, judge_id: str, origin: str = "") -> None:
        super().__init__(f"Judge '{judge_id}' not found.", origin=origin)
        self.judge_id = judge_id


# ── Dataset domain ────────────────────────────────────────────────────────────

class DatasetError(MistralObsError):
    """Base for dataset-related errors."""


class DatasetNotFoundError(DatasetError):
    """The requested dataset_id does not exist."""

    def __init__(self, dataset_id: str, origin: str = "") -> None:
        super().__init__(f"Dataset '{dataset_id}' not found.", origin=origin)
        self.dataset_id = dataset_id


# ── Agent domain ──────────────────────────────────────────────────────────────

class AgentError(MistralObsError):
    """Base for agent-related errors."""


class AgentNotFoundError(AgentError):
    """The requested agent_id does not exist."""

    def __init__(self, agent_id: str, origin: str = "") -> None:
        super().__init__(f"Agent '{agent_id}' not found.", origin=origin)
        self.agent_id = agent_id


