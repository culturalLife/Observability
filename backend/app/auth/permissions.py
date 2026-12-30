"""
app/auth/permissions.py
-----------------------
What a user can be allowed to do, and the roles the app starts with.

To add a permission: add it here, then use it in policy.py. The administrator has every
permission by rule, so new permissions never have to be added to the admin role.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Dict, Iterable, List

from app.auth.errors import InvalidInput

ADMIN_ROLE = "admin"


class Permission(StrEnum):
    READ = "observability:read"
    EVALUATE = "evaluations:run"
    ANNOTATE = "annotations:write"
    AUTOFIX_RUN = "autofix:run"
    AUTOFIX_APPROVE = "autofix:approve"
    HISTORY_DELETE = "history:delete"
    JUDGES_MANAGE = "judges:manage"
    DATASETS_WRITE = "datasets:write"


DESCRIPTIONS: Dict[Permission, str] = {
    Permission.READ: "Read traces, workflows, results and history",
    Permission.EVALUATE: "Run judges and trace scans",
    Permission.ANNOTATE: "Rate and comment on results",
    Permission.AUTOFIX_RUN: "Propose, verify and dismiss fixes",
    Permission.AUTOFIX_APPROVE: "Commit fixes and open pull requests",
    Permission.HISTORY_DELETE: "Delete Auto-Fix history records",
    Permission.JUDGES_MANAGE: "Create and delete judges, and save provider keys",
    Permission.DATASETS_WRITE: "Create, change and delete datasets",
}

_VIEWER = [Permission.READ]
_ENGINEER = [
    *_VIEWER, Permission.EVALUATE, Permission.ANNOTATE, Permission.AUTOFIX_RUN, Permission.DATASETS_WRITE,
]
_APPROVER = [*_ENGINEER, Permission.AUTOFIX_APPROVE]

DEFAULT_ROLES: List[Dict[str, Any]] = [
    {"name": ADMIN_ROLE, "description": "Everything, and manage users and roles", "permissions": []},
    {"name": "approver", "description": "Engineer work, plus commits and pull requests", "permissions": _APPROVER},
    {"name": "engineer", "description": "Read, evaluate, annotate, propose and verify", "permissions": _ENGINEER},
    {"name": "viewer", "description": "Read only", "permissions": _VIEWER},
]


def catalog() -> List[Dict[str, str]]:
    return [{"name": p.value, "description": DESCRIPTIONS[p]} for p in Permission]


def effective(role_name: str, stored: Iterable[str]) -> List[str]:
    """The permissions a role gives today. Names that no longer exist are ignored."""
    if role_name == ADMIN_ROLE:
        return [p.value for p in Permission]
    known = set(stored)
    return [p.value for p in Permission if p.value in known]


def validate(names: Iterable[str]) -> List[str]:
    """
    Known permission names in catalog order. Every page needs READ, so it is added when any
    other permission is given.
    """
    wanted = set(names)
    unknown = sorted(wanted - {p.value for p in Permission})
    if unknown:
        raise InvalidInput(f"Unknown permission: {', '.join(unknown)}")
    if wanted:
        wanted.add(Permission.READ.value)
    return [p.value for p in Permission if p.value in wanted]
