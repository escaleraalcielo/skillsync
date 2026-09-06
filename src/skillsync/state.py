"""skillsync state file (~/.skillsync/state.json).

The state records what skillsync itself did — which entries it created
and in which mode, plus the backup ledger. It is what lets ``sync``
distinguish a managed copy (installed deliberately in copy-fallback
mode) from a foreign copy (drift risk), and what makes ``restore``
possible.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

STATE_VERSION = 1


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class BackupRecord:
    id: str
    skill: str
    agent: str
    path: str
    reason: str
    createdAt: str


@dataclass
class State:
    version: int = STATE_VERSION
    entries: dict[str, dict[str, Any]] = field(default_factory=dict)
    backups: list[BackupRecord] = field(default_factory=list)
    path: Path | None = None

    def entry_key(self, agent: str, skill: str) -> str:
        return f"{agent}/{skill}"

    def get_entry(self, agent: str, skill: str) -> dict[str, Any] | None:
        return self.entries.get(self.entry_key(agent, skill))

    def record_entry(self, agent: str, skill: str, mode: str, ssot_hash: str) -> None:
        self.entries[self.entry_key(agent, skill)] = {
            "mode": mode,
            "installedAt": _now(),
            "ssotHash": ssot_hash,
        }

    def remove_entry(self, agent: str, skill: str) -> None:
        self.entries.pop(self.entry_key(agent, skill), None)

    def record_backup(self, backup: BackupRecord) -> None:
        self.backups.append(backup)

    def save(self) -> None:
        if self.path is None:
            raise ValueError("state has no path; set State.path before save()")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": self.version,
            "entries": self.entries,
            "backups": [vars(b) for b in self.backups],
        }
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)


def load_state(path: Path | None = None) -> State:
    """Load the state file; missing or broken file means a fresh State."""
    path = Path(path) if path else Path("~/.skillsync/state.json").expanduser()
    if not path.is_file():
        return State(path=path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return State(path=path)
    if not isinstance(data, dict):
        return State(path=path)
    backups = [
        BackupRecord(
            id=str(b.get("id", "")),
            skill=str(b.get("skill", "")),
            agent=str(b.get("agent", "")),
            path=str(b.get("path", "")),
            reason=str(b.get("reason", "")),
            createdAt=str(b.get("createdAt", "")),
        )
        for b in data.get("backups", [])
        if isinstance(b, dict)
    ]
    entries = data.get("entries", {})
    return State(
        version=int(data.get("version", STATE_VERSION)),
        entries=entries if isinstance(entries, dict) else {},
        backups=backups,
        path=path,
    )
