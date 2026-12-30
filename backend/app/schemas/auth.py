"""
app/schemas/auth.py
-------------------
Request models for sign-in, users and roles (app/api/v1/routes/auth.py, admin.py).
"""

from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field

_MAX_PASSWORD = 1024  # only a limit on the request; app/auth/security.py has the password rules


class SignInRequest(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=_MAX_PASSWORD)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(max_length=_MAX_PASSWORD)
    new_password: str = Field(max_length=_MAX_PASSWORD)


class CreateUserRequest(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=_MAX_PASSWORD)
    name: str = Field(default="", max_length=100)
    role_id: str


class UpdateUserRequest(BaseModel):
    name: Optional[str] = Field(default=None, max_length=100)
    role_id: Optional[str] = None
    is_active: Optional[bool] = None


class SetPasswordRequest(BaseModel):
    new_password: str = Field(max_length=_MAX_PASSWORD)


class CreateRoleRequest(BaseModel):
    name: str = Field(max_length=50)
    description: str = Field(default="", max_length=300)
    permissions: List[str] = Field(default_factory=list)


class UpdateRoleRequest(BaseModel):
    description: Optional[str] = Field(default=None, max_length=300)
    permissions: Optional[List[str]] = None
