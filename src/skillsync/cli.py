"""skillsync command-line interface.

v0 ships the read-only ``status`` command only. Everything that
mutates (sync, link, unlink, restore) is specified in docs/PLAN.md and
deliberately absent until its phase.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .scan import (
    BROKEN,
    KNOWN_TARGETS,
    MISSING,
    STATE_ORDER,
    detect_targets,
    discover_ssot,
    scan,
)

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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="skillsync",
        description="Keep AI-agent skill directories consistent with one shared library.",
    )
    parser.add_argument("--version", action="version", version="skillsync 0.1.0")
    sub = parser.add_subparsers(dest="command")

    status = sub.add_parser("status", help="Show the skills × agents matrix (read-only).")
    status.add_argument(
        "--root",
        type=Path,
        default=DEFAULT_SSOT,
        help="Source-of-truth skills directory (default: ~/.agents/skills).",
    )
    status.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    return parser


def _detect_extra_roots(root: Path) -> dict[str, Path]:
    """Suggest additional targets: ~/.*/skills dirs outside the known table."""
    known_paths = {str(Path(p).expanduser()) for p in KNOWN_TARGETS.values()}
    home = Path.home()
    extra: dict[str, Path] = {}
    if not home.is_dir():
        return extra
    for child in home.iterdir():
        if not child.name.startswith(".") or not child.is_dir():
            continue
        skills = child / "skills"
        if not skills.is_dir() or str(skills) in known_paths or skills == root:
            continue
        extra[child.name.lstrip(".")] = skills
    return extra


def cmd_status(args: argparse.Namespace) -> int:
    root = Path(args.root).expanduser()
    targets = detect_targets()
    report = scan(root, targets)

    if args.json:
        payload = report.to_json()
        extra = _detect_extra_roots(root)
        if extra:
            payload["suggested_targets"] = {k: str(v) for k, v in sorted(extra.items())}
        print(json.dumps(payload, indent=2))
        return 0

    skill_names = sorted(report.skills)
    agent_names = sorted(report.targets)

    if not report.skills:
        print(f"No skills found in {root} (a skill is a directory containing SKILL.md).")
        if not targets:
            print("No agent skill directories detected either.")
        return 0

    name_width = max(len(n) for n in skill_names) if skill_names else len("skill")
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
    if any(p.state == BROKEN for p in report.pairs):
        print(LEGEND)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "status":
        return cmd_status(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
