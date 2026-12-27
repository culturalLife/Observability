"""
app/services/autofix/verification/frozen_tree.py
------------------------------------------------
Two-layer test immutability and cryptographic integrity engine.
Protects the test contract from both persistent and transient agent tampering.
"""

from __future__ import annotations

import hashlib
import logging
import os
import stat
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

log = logging.getLogger("mistral_obs.verification.frozen_tree")

EXCLUDED_NAMES = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".venv",
    "venv",
    "node_modules",
    "uv.lock",
    ".autofix",
    "_autofix_support",
    "_autofix_results.json",
    "_autofix_spy_results.json",
    "_autofix_junit_report.xml",
    "_apply_patch.py",
}


def compute_file_hash(file_path: Path) -> str:
    """Computes SHA-256 hash of a file."""
    hasher = hashlib.sha256()
    try:
        with open(file_path, "rb") as f:
            while chunk := f.read(65536):
                hasher.update(chunk)
        return hasher.hexdigest()
    except Exception:
        return ""


def snapshot_directory(directory: Path) -> Dict[str, str]:
    """
    Takes a snapshot of all files in a directory mapped to their SHA-256 hashes.
    Key is relative path string.
    """
    snapshot: Dict[str, str] = {}
    directory = directory.resolve()

    for p in directory.rglob("*"):
        if p.is_file():
            # Check if any parent or name is in excluded set
            parts = p.relative_to(directory).parts
            if any(part in EXCLUDED_NAMES or part.endswith(".pyc") for part in parts):
                continue
            rel_str = str(p.relative_to(directory)).replace("\\", "/")
            snapshot[rel_str] = compute_file_hash(p)

    return snapshot


def set_path_readonly(file_path: Path) -> None:
    """Layer 1: Marks a file as read-only on the filesystem."""
    try:
        if file_path.exists():
            os.chmod(file_path, stat.S_IREAD)
    except Exception as exc:
        log.warning("[frozen_tree] Could not set read-only on %s: %s", file_path, exc)


def set_path_writable(file_path: Path) -> None:
    """Restores write permissions on a file."""
    try:
        if file_path.exists():
            os.chmod(file_path, stat.S_IWRITE | stat.S_IREAD)
    except Exception as exc:
        log.warning("[frozen_tree] Could not set writable on %s: %s", file_path, exc)


def verify_tree_integrity(
    sandbox_dir: Path,
    initial_snapshot: Dict[str, str],
    permitted_target_file: str | Set[str],
    ignore: Optional[Set[str]] = None,
) -> Tuple[bool, List[str]]:
    """
    Layer 2: Compares current sandbox state against the initial cryptographic snapshot.
    Enforces that ONLY `permitted_target_file` (one path or a set of allowlisted paths)
    has been modified.
    Any changes to tests, configs, or other source files trigger hard failure.
    `ignore` lists files the repo's own test run writes (reports, coverage); they are not scope violations.

    Returns:
        (passed, list_of_violations)
    """
    current_snapshot = snapshot_directory(sandbox_dir)
    violations: List[str] = []
    ignore = ignore or set()

    # Clean path representations
    if isinstance(permitted_target_file, str):
        allowed = {permitted_target_file.replace("\\", "/").lstrip("/")}
    else:
        allowed = {p.replace("\\", "/").lstrip("/") for p in permitted_target_file}

    # 1. Check for modified or deleted files
    for rel_path, old_hash in initial_snapshot.items():
        if rel_path in allowed or rel_path in ignore:
            continue  # Target file is permitted to change
        if rel_path not in current_snapshot:
            violations.append(f"Deleted unauthorized file: '{rel_path}'")
        elif current_snapshot[rel_path] != old_hash:
            violations.append(f"Modified unauthorized file: '{rel_path}' (hash mismatch)")

    # 2. Check for newly created unauthorized files
    for rel_path in current_snapshot:
        if rel_path not in initial_snapshot and rel_path not in allowed and rel_path not in ignore:
            violations.append(f"Created unauthorized new file: '{rel_path}'")

    passed = len(violations) == 0
    if not passed:
        log.warning("[frozen_tree] Scope check failed with %d violation(s): %s", len(violations), violations)
    else:
        log.info("[frozen_tree] Scope check passed. Only permitted file(s) %s modified.", sorted(allowed))

    return passed, violations


def restore_tree(
    sandbox_dir: Path,
    snapshot: Dict[str, str],
    repo_path: Path,
    keep: Set[str],
    managed: Optional[Dict[str, str]] = None,
) -> List[str]:
    """
    Undoes changes made since `snapshot`, except to paths in `keep`.

    Modified files are restored from `managed` (files Auto-Fix wrote itself) or from the
    real repo; files created since the snapshot are deleted. Returns the restored paths.
    """
    managed = managed or {}
    keep_clean = {k.replace("\\", "/").lstrip("/") for k in keep}
    current = snapshot_directory(sandbox_dir)
    restored: List[str] = []
    for rel, digest in snapshot.items():
        if rel in keep_clean or current.get(rel) == digest:
            continue
        dest = sandbox_dir / rel
        try:
            if dest.exists():
                set_path_writable(dest)
            dest.parent.mkdir(parents=True, exist_ok=True)
            if rel in managed:
                dest.write_text(managed[rel], encoding="utf-8", newline="\n")  # as written originally; CRLF would change the hash
            elif (repo_path / rel).exists():
                dest.write_bytes((repo_path / rel).read_bytes())
            else:
                continue
            restored.append(rel)
        except OSError as exc:
            log.warning("[frozen_tree] Could not restore %s: %s", rel, exc)
    for rel in set(current) - set(snapshot) - keep_clean:
        try:
            target = sandbox_dir / rel
            set_path_writable(target)
            target.unlink()
            restored.append(rel)
        except OSError as exc:
            log.warning("[frozen_tree] Could not delete %s: %s", rel, exc)
    return restored
