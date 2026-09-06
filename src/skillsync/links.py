"""Link creation, safe removal, backup, and restore.

Windows-first: junctions need no privileges, symlinks do, copies always
work. "auto" mode tries junction → symlink → copy and records which one
was used so later runs can tell a deliberate copy from drift.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from .scan import dir_hash

MODE_AUTO = "auto"
MODE_JUNCTION = "junction"
MODE_SYMLINK = "symlink"
MODE_COPY = "copy"


def _is_windows() -> bool:
    return sys.platform == "win32"


def make_junction(link_path: Path, target_dir: Path) -> None:
    """Create a directory junction (Windows only, no privileges needed)."""
    if not _is_windows():
        raise OSError("junctions are Windows-only")
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link_path), str(target_dir)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise OSError(f"mklink /J failed: {result.stderr.strip() or result.stdout.strip()}")


def make_symlink(link_path: Path, target_dir: Path) -> None:
    os.symlink(target_dir, link_path, target_is_directory=True)


def make_copy(link_path: Path, target_dir: Path) -> None:
    shutil.copytree(target_dir, link_path)


def create_link(
    entry_path: Path,
    ssot_dir: Path,
    mode: str = MODE_AUTO,
) -> str:
    """Create ``entry_path`` pointing at ``ssot_dir``.

    Returns the mode actually used. Callers must ensure ``entry_path``
    does not already exist. With mode="auto" the order is junction →
    symlink → copy; explicit modes raise on failure instead of falling
    back.
    """
    entry_path.parent.mkdir(parents=True, exist_ok=True)
    order: list[str]
    if mode == MODE_JUNCTION:
        order = [MODE_JUNCTION]
    elif mode == MODE_SYMLINK:
        order = [MODE_SYMLINK]
    elif mode == MODE_COPY:
        order = [MODE_COPY]
    else:
        order = [MODE_JUNCTION, MODE_SYMLINK, MODE_COPY] if _is_windows() else [
            MODE_SYMLINK,
            MODE_COPY,
        ]

    makers = {
        MODE_JUNCTION: make_junction,
        MODE_SYMLINK: make_symlink,
        MODE_COPY: make_copy,
    }
    last_error: Exception | None = None
    for candidate in order:
        try:
            makers[candidate](entry_path, ssot_dir)
            return candidate
        except OSError as exc:
            last_error = exc
    raise OSError(f"could not create link at {entry_path}: {last_error}")


def backup_timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def backup_entry(
    entry_path: Path,
    skill: str,
    backup_dir: Path,
) -> Path:
    """Move a real directory out of the target into the backup area.

    Returns the backup path. Links are cheap to recreate, so only real
    directories are backed up; callers pass links to
    :func:`remove_entry` instead.
    """
    if not entry_path.is_dir() or entry_path.is_symlink():
        raise ValueError(f"refusing to back up non-directory entry: {entry_path}")
    stamp = backup_timestamp()
    dest = backup_dir / skill / f"{stamp}"
    if dest.exists():
        dest = backup_dir / skill / f"{stamp}.{os.getpid()}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(entry_path), str(dest))
    return dest


def remove_entry(entry_path: Path) -> None:
    """Remove a link/junction entry (content lives in the SSOT).

    Order matters: on POSIX, ``is_dir()`` follows symlinks, so a
    directory-symlink must be unlinked, never rmdir'ed. Windows
    junctions are not symlinks (is_symlink is False) and rmdir unlinks
    them, which is why this worked locally before the symlink branch.
    """
    if entry_path.is_symlink():
        entry_path.unlink()
        return
    if entry_path.is_dir():
        os.rmdir(entry_path)
        return
    entry_path.unlink(missing_ok=True)


def prune_backups(backup_dir: Path, skill: str, keep: int) -> list[Path]:
    """Keep only the newest ``keep`` backups for one skill. Returns removed paths."""
    skill_dir = backup_dir / skill
    if not skill_dir.is_dir():
        return []
    stamps = sorted(p for p in skill_dir.iterdir() if p.is_dir())
    excess = stamps[:-keep] if keep > 0 else stamps
    for path in excess:
        shutil.rmtree(path)
    return excess


def verify_entry(entry_path: Path, ssot_dir: Path) -> bool:
    """True when the entry resolves to the SSOT directory and it is intact."""
    if not entry_path.exists() or not ssot_dir.is_dir():
        return False
    if Path(os.path.realpath(entry_path)) == Path(os.path.realpath(ssot_dir)):
        return True
    if entry_path.is_dir():
        return dir_hash(entry_path) == dir_hash(ssot_dir)
    return False
