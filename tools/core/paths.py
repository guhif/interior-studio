"""Portable path resolution and strict sandbox/traversal guards."""
from __future__ import annotations

import os
from pathlib import Path


class PathSecurityError(ValueError):
    """Raised when a path escapes the InteriorStudio root or uses forbidden symlinks."""


def get_studio_root() -> Path:
    """Resolve portable InteriorStudio root from env var or relative to this file."""
    env_root = os.environ.get("INTERIOR_STUDIO_ROOT")
    if env_root:
        return Path(env_root).resolve()
    # tools/core/paths.py -> InteriorStudio/
    return Path(__file__).resolve().parents[2]


def ensure_within_root(target: Path, root: Path | None = None, allow_missing: bool = True) -> Path:
    """Ensure `target` resolves strictly inside `root` without symlink escape."""
    base = (root or get_studio_root()).resolve()
    candidate = target if target.is_absolute() else (base / target)

    # Check every existing ancestor for symlinks/junctions pointing outside base
    parts_check = candidate
    while True:
        if parts_check.exists() and parts_check.is_symlink():
            real_link = parts_check.resolve()
            try:
                real_link.relative_to(base)
            except ValueError as exc:
                raise PathSecurityError(f"Symlink escapes workspace root: {parts_check} -> {real_link}") from exc
        if parts_check == parts_check.parent or parts_check == base:
            break
        parts_check = parts_check.parent

    resolved = candidate.resolve(strict=not allow_missing)
    try:
        resolved.relative_to(base)
    except ValueError as exc:
        raise PathSecurityError(f"Path escapes workspace root ({base}): {resolved}") from exc
    return resolved


def rel_posix(path: Path, root: Path | None = None) -> str:
    """Return a portable forward-slash relative path from studio root."""
    base = (root or get_studio_root()).resolve()
    return path.resolve().relative_to(base).as_posix()


def project_dir(project_id: str, root: Path | None = None) -> Path:
    """Return safe project directory path (supports optional INTERIOR_PROJECTS_DIR override)."""
    if not project_id or "/" in project_id or "\\" in project_id or ".." in project_id:
        raise PathSecurityError(f"Invalid project_id: {project_id!r}")
    env_pdir = os.environ.get("INTERIOR_PROJECTS_DIR")
    if env_pdir and root is None:
        pbase = Path(env_pdir).resolve()
        return ensure_within_root(pbase / project_id, pbase)
    base = (root or get_studio_root()).resolve()
    return ensure_within_root(base / "projects" / project_id, base)
