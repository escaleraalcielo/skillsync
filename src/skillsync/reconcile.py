"""Reconciliation: build a plan from a scan report, apply it idempotently.

The target state is simple: every SSOT skill is linked into every
enabled agent target. Anything else (missing, copy, drift, broken)
gets one well-defined action. ``foreign`` entries are never touched —
agents manage their own native skills.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import links
from .config import Config
from .scan import (
    BROKEN,
    COPY,
    DRIFT,
    LINK,
    MISSING,
    Report,
    dir_hash,
)
from .state import BackupRecord, State

ACTION_LINK = "link"            # create link (missing / after cleanup)
ACTION_BACKUP_LINK = "backup+link"  # back up real dir, then link
ACTION_REMOVE = "remove"        # remove broken link, then link on apply
ACTION_NONE = "none"


@dataclass(frozen=True)
class Action:
    action: str
    agent: str
    skill: str
    state: str
    detail: str = ""


def agent_enabled(agent: str, config: Config) -> bool:
    if agent in config.disabled_agents:
        return False
    return True


def build_plan(
    report: Report,
    state: State,
    config: Config,
    *,
    agents: list[str] | None = None,
    only_skill: str | None = None,
) -> list[Action]:
    """Compute the action list. Pure — reads nothing, writes nothing."""
    plan: list[Action] = []
    for pair in report.pairs:
        if agents is not None and pair.agent not in agents:
            continue
        if not agent_enabled(pair.agent, config):
            continue
        if only_skill is not None and pair.skill != only_skill:
            continue

        if pair.state == LINK:
            continue
        if pair.state == MISSING:
            plan.append(Action(ACTION_LINK, pair.agent, pair.skill, pair.state))
        elif pair.state in (DRIFT, COPY):
            plan.append(Action(ACTION_BACKUP_LINK, pair.agent, pair.skill, pair.state, pair.detail))
        elif pair.state == BROKEN:
            plan.append(Action(ACTION_REMOVE, pair.agent, pair.skill, pair.state, pair.detail))
        # FOREIGN never appears in scan pairs (foreign entries are collected
        # separately and are not actionable).
    return plan


def apply_plan(
    plan: list[Action],
    report: Report,
    state: State,
    config: Config,
    *,
    backup_dir: Path,
    dry_run: bool = False,
    log: Any = print,
) -> dict[str, int]:
    """Execute the plan. Returns counters. Idempotent: a second run on a
    reconciled tree produces an empty plan."""
    ssot_dirs = report.skills
    target_dirs = report.targets
    applied = {"link": 0, "backup+link": 0, "remove": 0}
    say = log if callable(log) else (lambda _message: None)

    for action in plan:
        entry = target_dirs[action.agent] / action.skill
        ssot_dir = ssot_dirs[action.skill]
        mode_pref = config.link_mode

        if action.action == ACTION_REMOVE:
            if dry_run:
                say(f"would remove broken link {entry}")
                continue
            links.remove_entry(entry)
            state.remove_entry(action.agent, action.skill)
            applied["remove"] += 1
            say(f"removed broken link {entry}")

        if action.action in (ACTION_LINK, ACTION_BACKUP_LINK):
            if entry.exists() or entry.is_symlink():
                if dry_run:
                    say(f"would back up {entry} -> {backup_dir}")
                    continue
                dest = links.backup_entry(entry, action.skill, backup_dir)
                record = BackupRecord(
                    id=f"{action.agent}/{action.skill}/{dest.name}",
                    skill=action.skill,
                    agent=action.agent,
                    path=str(dest),
                    reason=f"was {action.state}",
                    createdAt=links.backup_timestamp(),
                )
                state.record_backup(record)
                applied["backup+link"] += 1
                say(f"backed up {entry} -> {dest}")

            if dry_run:
                say(f"would link {entry} -> {ssot_dir}")
                continue
            used = links.create_link(entry, ssot_dir, mode_pref)
            state.record_entry(action.agent, action.skill, used, dir_hash(ssot_dir))
            applied["link"] += 1
            say(f"linked {entry} -> {ssot_dir} ({used})")

    if not dry_run:
        config_excess = [
            links.prune_backups(backup_dir, skill, config.backup_keep)
            for skill in {a.skill for a in plan}
        ]
        pruned = sum(len(paths) for paths in config_excess)
        if pruned:
            say(f"pruned {pruned} old backup(s)")

    return applied
