"""Configuration for skillsync.

Config lives at ``~/.skillsync/config.json`` and is optional — every
key has a safe default. Unknown agents are never touched unless they
are in the built-in table or explicitly listed under ``extra_agents``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_DIR = Path("~/.skillsync").expanduser()
DEFAULT_STATE_PATH = DEFAULT_CONFIG_DIR / "state.json"
DEFAULT_BACKUP_DIR = DEFAULT_CONFIG_DIR / "backups"

# Modes for creating a target entry, in preference order for "auto".
VALID_MODES = ("auto", "junction", "symlink", "copy")


@dataclass
class Config:
    disabled_agents: set[str] = field(default_factory=set)
    extra_agents: dict[str, str] = field(default_factory=dict)  # name -> skills dir
    link_mode: str = "auto"
    backup_keep: int = 20
    path: Path | None = None

    @property
    def uses_custom_mode(self) -> bool:
        return self.link_mode != "auto"


def _validate(data: dict[str, Any], path: Path) -> Config:
    mode = str(data.get("link_mode", "auto"))
    if mode not in VALID_MODES:
        raise ValueError(
            f"{path}: link_mode must be one of {list(VALID_MODES)}, got {mode!r}"
        )
    disabled = data.get("disabled_agents", [])
    extra = data.get("extra_agents", {})
    keep = data.get("backup_keep", 20)
    return Config(
        disabled_agents={str(a) for a in disabled if isinstance(a, str)},
        extra_agents={
            str(k): str(v) for k, v in extra.items() if isinstance(k, str) and isinstance(v, str)
        }
        if isinstance(extra, dict)
        else {},
        link_mode=mode,
        backup_keep=int(keep) if isinstance(keep, (int, float)) else 20,
        path=path,
    )


def load_config(path: Path | None = None) -> Config:
    """Load config.json; missing or empty file means defaults."""
    path = Path(path) if path else DEFAULT_CONFIG_DIR / "config.json"
    if not path.is_file():
        return Config(path=path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        # A broken config must not take the tool down: defaults + warning
        # surfaced by callers that care.
        return Config(path=path)
    if not isinstance(data, dict):
        return Config(path=path)
    return _validate(data, path)
