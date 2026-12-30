"""
app/auth/security.py
--------------------
Password rules, password hashing (bcrypt) and session tokens.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from functools import lru_cache

import bcrypt

from app.auth.errors import InvalidInput

PASSWORD_MIN_LENGTH = 8
# bcrypt reads only the first 72 bytes, so a longer password would be cut without notice.
PASSWORD_MAX_BYTES = 72
BCRYPT_ROUNDS = 12

_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s.]+")


def clean_email(email: str) -> str:
    return email.strip().lower()


def validate_email(email: str) -> str:
    value = clean_email(email)
    if len(value) > 254 or not _EMAIL.fullmatch(value):
        raise InvalidInput("Enter a correct email address.")
    return value


def validate_password(password: str) -> None:
    rules = (
        (len(password) >= PASSWORD_MIN_LENGTH, f"at least {PASSWORD_MIN_LENGTH} characters"),
        (any(c.isupper() for c in password), "a capital letter"),
        (any(c.islower() for c in password), "a small letter"),
        (any(c.isdigit() for c in password), "a number"),
    )
    missing = [text for ok, text in rules if not ok]
    if missing:
        raise InvalidInput(f"The password must have {', '.join(missing)}.")
    if len(password.encode("utf-8")) > PASSWORD_MAX_BYTES:
        raise InvalidInput(f"The password is too long. The maximum is {PASSWORD_MAX_BYTES} bytes.")


def _bcrypt_hash(raw: bytes) -> str:
    return bcrypt.hashpw(raw, bcrypt.gensalt(BCRYPT_ROUNDS)).decode("ascii")


def hash_password(password: str) -> str:
    validate_password(password)
    return _bcrypt_hash(password.encode("utf-8"))


def verify_password(password: str, password_hash: str) -> bool:
    raw = password.encode("utf-8")
    if len(raw) > PASSWORD_MAX_BYTES:
        return False
    return bcrypt.checkpw(raw, password_hash.encode("ascii"))


@lru_cache(maxsize=1)
def unknown_user_hash() -> str:
    """
    A hash that matches no password. Checking against it for an unknown account takes as long as
    a real check, so the reply time does not show which accounts exist.
    """
    return _bcrypt_hash(secrets.token_bytes(16))


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
