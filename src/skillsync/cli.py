"""skillsync command-line interface.

Read-only commands: status, drift. Mutating commands: sync, link,
unlink, restore. Mutations always back up real directories first and
record what they did in the state file, so every change is reversible.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .config import Config, load_config
from .links import backup_entry, create_link, remove_entry, verify_entry
from .reconcile import apply_plan, build_plan
from .scan import (
    BROKEN,
    KNOWN_TARGETS,
    LINK,
    STATE_ORDER,
    detect_targets,
    discover_ssot,
    scan,
    dir_hash,
)
from .state import BackupRecord, load_state

DEFAULT_SSOT = Path("~/.agents/skills").expanduser()

STATE_GLYPH = {
    "link": "L",
    "copy": "C",
    "drift": "D",
    "missing": "M",
    "foreign": "F",
    "broken": "X",
}

LEGEND = "L=link C=copy D=drift M=missing X=broken F=foreign"


def _state_path() -> Path:
    return Path(os.environ.get("SKILLSYNC_STATE", "~/.skillsync/state.json")).expanduser()


def _config_path() -> Path:
    return Path(os.environ.get("SKILLSYNC_CONFIG", "~/.skillsync/config.json")).expanduser()


def _backup_dir() -> Path:
    return Path(os.environ.get("SKILLSYNC_BACKUP_DIR", "~/.skillsync/backups")).expanduser()


def _lockfile_for(root: Path) -> Path:
    # npx skills keeps its lockfile next to the shared skills directory.
    return root.parent / ".skill-lock.json"


def _load_lockfile(root: Path) -> dict[str, dict]:
    path = _lockfile_for(root)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    skills = data.get("skills")
    return skills if isinstance(skills, dict) else {}


def _targets_with_config(config: Config) -> dict[str, Path]:
    """Built-in detected targets plus explicitly configured extra agents."""
    targets = detect_targets()
    for name, raw in config.extra_agents.items():
        path = Path(raw).expanduser()
        if path.is_dir():
            targets[name] = path
    return targets


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="skillsync",
        description="Keep AI-agent skill directories consistent with one shared library.",
    )
    parser.add_argument("--version", action="version", version="skillsync 0.1.0")
    sub = parser.add_subparsers(dest="command")

    status = sub.add_parser("status", help="Show the skills × agents matrix (read-only).")
    status.add_argument("--root", type=Path, default=DEFAULT_SSOT)
    status.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    drift = sub.add_parser("drift", help="Report copies that diverged and SSOT skills changed since install.")
    drift.add_argument("--root", type=Path, default=DEFAULT_SSOT)
    drift.add_argument("--json", action="store_true")

    sync = sub.add_parser("sync", help="Reconcile agent targets: link missing, convert copies, repair broken.")
    sync.add_argument("--root", type=Path, default=DEFAULT_SSOT)
    sync.add_argument("--agent", action="append", default=[], help="Limit to one agent (repeatable).")
    sync.add_argument("--only", metavar="SKILL", help="Limit to one skill.")
    sync.add_argument("--dry-run", action="store_true", help="Print the plan without touching anything.")
    sync.add_argument(
        "--yes",
        action="store_true",
        help="Required when --root is non-default and no --agent scope is given.",
    )
    sync.add_argument("--json", action="store_true")

    link = sub.add_parser("link", help="Link one skill into one agent target.")
    link.add_argument("skill")
    link.add_argument("--agent", required=True)
    link.add_argument("--root", type=Path, default=DEFAULT_SSOT)
    link.add_argument("--mode", choices=("auto", "junction", "symlink", "copy"), default="auto")

    unlink = sub.add_parser("unlink", help="Remove one skill from one agent target.")
    unlink.add_argument("skill")
    unlink.add_argument("--agent", required=True)
    unlink.add_argument("--force", action="store_true", help="Remove (with backup) even real directories.")

    restore = sub.add_parser("restore", help="List backups or restore one by id.")
    restore.add_argument("backup_id", nargs="?", help="Backup id from --list.")
    restore.add_argument("--list", action="store_true", help="List available backups.")

    return parser


def _detect_extra_roots(root: Path) -> dict[str, Path]:
    """Suggest additional targets: ~/.*/skills dirs outside the known table."""
    known_paths = {str(Path(p).expanduser()) for p in KNOWN_TARGETS.values()}
    home = Path.home()
    extra: dict[str, Path] = {}
    if not home.is_dir():
        return extra
    for child in sorted(home.iterdir(), key=lambda p: p.name):
        if not child.name.startswith(".") or not child.is_dir():
            continue
        skills = child / "skills"
        if not skills.is_dir() or str(skills) in known_paths or skills == root:
            continue
        extra[child.name.lstrip(".")] = skills
    return extra


def cmd_status(args: argparse.Namespace) -> int:
    root = Path(args.root).expanduser()
    config = load_config(_config_path())
    report = scan(root, _targets_with_config(config))
    lock = _load_lockfile(root)

    if args.json:
        payload = report.to_json()
        payload["provenance"] = {
            skill: meta.get("source", "") for skill, meta in sorted(lock.items())
        }
        extra = _detect_extra_roots(root)
        if extra:
            payload["suggested_targets"] = {k: str(v) for k, v in sorted(extra.items())}
        print(json.dumps(payload, indent=2))
        return 0

    skill_names = sorted(report.skills)
    agent_names = sorted(report.targets)

    if not report.skills:
        print(f"No skills found in {root} (a skill is a directory containing SKILL.md).")
        if not agent_names:
            print("No agent skill directories detected either.")
        return 0

    name_width = max(len(n) for n in skill_names)
    header = "skill".ljust(name_width) + "  " + "  ".join(a[:12].ljust(12) for a in agent_names)
    print(header)
    print("-" * len(header))
    for skill in skill_names:
        row = skill.ljust(name_width) + "  "
        row += "  ".join(
            STATE_GLYPH.get(report.state_of(skill, a), "?").ljust(12) for a in agent_names
        )
        print(row)
    print()
    counts = report.counts()
    summary = ", ".join(f"{counts[s]} {s}" for s in STATE_ORDER if counts.get(s))
    print(f"{len(skill_names)} skills × {len(agent_names)} agents — {summary or 'nothing scanned'}")
    print(f"SSOT: {root}")
    if lock:
        tracked = sum(1 for s in skill_names if s in lock)
        print(f"provenance: {tracked}/{len(skill_names)} skills tracked in {_lockfile_for(root).name}")

    for agent, names in sorted(report.foreign_by_agent.items()):
        shown = ", ".join(names[:4]) + (f", +{len(names) - 4} more" if len(names) > 4 else "")
        print(f"foreign in {agent}: {shown}")

    extra = _detect_extra_roots(root)
    if extra:
        print("suggested targets: " + ", ".join(sorted(extra)) + " (not scanned)")

    drifted = [p for p in report.pairs if p.state == "drift"]
    for p in drifted[:5]:
        print(f"drift: {p.skill} @ {p.agent} differs from SSOT")
    if len(drifted) > 5:
        print(f"... and {len(drifted) - 5} more drifted pairs")
    if drifted or any(p.state == BROKEN for p in report.pairs):
        print(LEGEND)
    return 0


def cmd_drift(args: argparse.Namespace) -> int:
    root = Path(args.root).expanduser()
    config = load_config(_config_path())
    report = scan(root, _targets_with_config(config))
    lock = _load_lockfile(root)

    drifted_pairs = [p for p in report.pairs if p.state == "drift"]
    ssot_changed = []
    for skill, meta in sorted(lock.items()):
        expected = meta.get("skillFolderHash")
        if expected and skill in report.skills:
            if dir_hash(report.skills[skill]) != expected:
                ssot_changed.append(skill)

    if args.json:
        print(json.dumps({
            "drifted": [
                {"skill": p.skill, "agent": p.agent, "detail": p.detail} for p in drifted_pairs
            ],
            "ssot_changed_since_install": ssot_changed,
        }, indent=2))
        return 0

    if not drifted_pairs and not ssot_changed:
        print("no drift: every entry matches the SSOT and nothing changed since install")
        return 0
    for p in drifted_pairs:
        print(f"drift: {p.skill} @ {p.agent} differs from SSOT")
    for skill in ssot_changed:
        print(f"ssot-changed: {skill} differs from its installed hash in the lockfile")
    return 0


def cmd_sync(args: argparse.Namespace) -> int:
    root = Path(args.root).expanduser()
    # Guard against exactly the accident a tmp/test root invites: a
    # non-default SSOT plus no agent scope would fan the plan out over
    # every detected agent on the machine.
    if (
        not args.dry_run
        and not args.json
        and root != DEFAULT_SSOT
        and not args.agent
        and not args.yes
    ):
        print(
            "refusing to sync a non-default --root across all detected agents\n"
            "without an explicit scope: pass --agent <name> (repeatable) or --yes",
            file=sys.stderr,
        )
        return 1
    config = load_config(_config_path())
    report = scan(root, _targets_with_config(config))
    state = load_state(_state_path())

    plan = build_plan(
        report, state, config,
        agents=args.agent or None,
        only_skill=args.only,
    )
    if not plan:
        print("nothing to do: every enabled target is already reconciled")
        return 0

    if args.json:
        print(json.dumps([
            {"action": a.action, "agent": a.agent, "skill": a.skill, "state": a.state}
            for a in plan
        ], indent=2))
    else:
        print(f"plan: {len(plan)} action(s)" + (" (dry run)" if args.dry_run else ""))
        for a in plan:
            print(f"  {a.action:<13} {a.agent}/{a.skill} ({a.state})")

    if not args.dry_run:
        applied = apply_plan(
            plan, report, state, config,
            backup_dir=_backup_dir(),
            dry_run=False,
            log=lambda _m: None,
        )
        state.save()
        print(
            f"applied: {applied['link']} linked, "
            f"{applied['backup+link']} backed up, {applied['remove']} removed"
        )
    return 0


def cmd_link(args: argparse.Namespace) -> int:
    root = Path(args.root).expanduser()
    skills = discover_ssot(root)
    if args.skill not in skills:
        print(f"unknown skill {args.skill!r} in {root}", file=sys.stderr)
        return 1
    config = load_config(_config_path())
    targets = _targets_with_config(config)
    if args.agent not in targets:
        print(
            f"unknown or not-detected agent {args.agent!r}; detected: {', '.join(sorted(targets))}",
            file=sys.stderr,
        )
        return 1

    entry = targets[args.agent] / args.skill
    state = load_state(_state_path())
    if entry.exists() or entry.is_symlink():
        if verify_entry(entry, skills[args.skill]):
            print(f"{args.agent}/{args.skill} already linked")
            return 0
        dest = backup_entry(entry, args.skill, _backup_dir())
        state.record_backup(BackupRecord(
            id=f"{args.agent}/{args.skill}/{dest.name}",
            skill=args.skill, agent=args.agent, path=str(dest),
            reason="link over existing entry", createdAt="",
        ))
        print(f"backed up {entry} -> {dest}")

    used = create_link(entry, skills[args.skill], args.mode)
    state.record_entry(args.agent, args.skill, used, dir_hash(skills[args.skill]))
    state.save()
    print(f"linked {entry} -> {skills[args.skill]} ({used})")
    return 0


def cmd_unlink(args: argparse.Namespace) -> int:
    config = load_config(_config_path())
    targets = _targets_with_config(config)
    if args.agent not in targets:
        print(f"unknown or not-detected agent {args.agent!r}", file=sys.stderr)
        return 1
    entry = targets[args.agent] / args.skill
    state = load_state(_state_path())

    if entry.is_symlink() or not entry.exists():
        remove_entry(entry)
        state.remove_entry(args.agent, args.skill)
        state.save()
        print(f"unlinked {entry}")
        return 0
    if entry.is_dir():
        if not args.force:
            print(
                f"{entry} is a real directory; re-run with --force to back it up and remove",
                file=sys.stderr,
            )
            return 1
        dest = backup_entry(entry, args.skill, _backup_dir())
        state.record_backup(BackupRecord(
            id=f"{args.agent}/{args.skill}/{dest.name}",
            skill=args.skill, agent=args.agent, path=str(dest),
            reason="unlink --force", createdAt="",
        ))
        state.remove_entry(args.agent, args.skill)
        state.save()
        print(f"backed up and removed {entry} -> {dest}")
        return 0
    entry.unlink(missing_ok=True)
    state.remove_entry(args.agent, args.skill)
    state.save()
    print(f"removed {entry}")
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    state = load_state(_state_path())
    if args.list or not args.backup_id:
        if not state.backups:
            print("no backups recorded")
            return 0
        for b in state.backups:
            exists = "ok" if Path(b.path).exists() else "MISSING"
            print(f"{b.id:<48} {b.createdAt:<21} {b.reason:<28} [{exists}]")
        return 0

    match = next((b for b in state.backups if b.id == args.backup_id), None)
    if match is None:
        print(f"no backup with id {args.backup_id!r} (see: skillsync restore --list)", file=sys.stderr)
        return 1
    src = Path(match.path)
    if not src.is_dir():
        print(f"backup content missing: {src}", file=sys.stderr)
        return 1
    config = load_config(_config_path())
    targets = _targets_with_config(config)
    target_dir = targets.get(match.agent)
    if target_dir is None:
        print(f"agent {match.agent!r} no longer detected; restore manually from {src}", file=sys.stderr)
        return 1
    entry = target_dir / match.skill
    if entry.exists() or entry.is_symlink():
        remove_entry(entry)
    import shutil

    shutil.move(str(src), str(entry))
    state.backups = [b for b in state.backups if b.id != match.id]
    state.save()
    print(f"restored {entry} (as a copy; re-run 'skillsync sync' to link instead)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "status": cmd_status,
        "drift": cmd_drift,
        "sync": cmd_sync,
        "link": cmd_link,
        "unlink": cmd_unlink,
        "restore": cmd_restore,
    }
    handler = handlers.get(args.command)
    if handler is None:
        parser.print_help()
        return 2
    return handler(args)


if __name__ == "__main__":
    sys.exit(main())
