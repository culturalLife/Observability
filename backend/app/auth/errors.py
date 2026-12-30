"""
app/auth/errors.py
------------------
Errors of the auth module. The route layer turns them into HTTP responses.
"""

from __future__ import annotations

from app.core.exceptions import MistralObsError


class AuthError(MistralObsError):
    """Base for sign-in and account errors. The message is safe to show to the user."""


class InvalidCredentials(AuthError):
    def __init__(self) -> None:
        super().__init__("The email address or the password is not correct.")


class TooManyAttempts(AuthError):
    def __init__(self, retry_after_s: int) -> None:
        super().__init__(f"Too many failed sign-ins. Try again in {retry_after_s} seconds.")
        self.retry_after_s = retry_after_s


class NotSetUp(AuthError):
    def __init__(self) -> None:
        super().__init__(
            "There is no administrator account. Set ADMIN_EMAIL and ADMIN_PASSWORD in backend/.env "
            "and restart the backend, or run: uv run python -m app.auth.cli"
        )


class InvalidInput(AuthError):
    """A value is not acceptable (weak password, unknown permission, bad email address)."""


class NotFound(AuthError):
    """The user or role does not exist."""


class Conflict(AuthError):
    """The change does not fit the current state (duplicate, role in use, protected account)."""
