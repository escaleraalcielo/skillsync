"""skillsync — one skill library, every agent.

Read-only discovery for v0: find the source-of-truth skill library,
enumerate agent target directories, and classify every (skill, target)
pair as ``link`` / ``copy`` / ``drift`` / ``missing`` / ``foreign`` /
``broken``.

Link detection deliberately avoids ``os.readlink``: a directory
junction on Windows and a symlink on POSIX both satisfy
``os.path.realpath(entry) == realpath(ssot_dir)``, which is the only
cross-platform question we actually care about in v0.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SKILL_MARKER = "SKILL.md"

# Entry states for a (skill, target) pair.
LINK = "link"        # resolves into the SSOT skill directory (symlink or junction)
COPY = "copy"        # real directory whose content hash equals the SSOT hash
DRIFT = "drift"      # real directory whose content differs from the SSOT
MISSING = "missing"  # SSOT skill absent from this target
FOREIGN = "foreign"  # target entry that is not an SSOT skill (agent-native, etc.)
BROKEN = "broken"    # link whose destination no longer exists

STATE_ORDER = (LINK, COPY, DRIFT, MISSING, BROKEN, FOREIGN)

# Built-in agent targets. Auto-detection may add more; config overrides all.
KNOWN_TARGETS: dict[str, str] = {
    "claude-code": "~/.claude/skills",
    "codex": "~/.codex/skills",
    "zcode": "~/.zcode/skills",
    "opencode": "~/.config/opencode/skills",
    "gemini-cli": "~/.gemini/skills",
    "cursor": "~/.cursor/skills",
}


def _isjunction(path: Path) -> bool:
    isjunction = getattr(os.path, "isjunction", None)
    return bool(isjunction(path)) if isjunction else False


def dir_hash(path: Path) -> str:
    """Stable content hash of a directory tree (order-independent).

    Includes relative paths so an empty-vs-missing file and a rename are
    both visible in the hash.
    """
    digest = hashlib.sha256()
    root = Path(path)
    for item in sorted(root.rglob("*"), key=lambda p: p.as_posix()):
        rel = item.relative_to(root).as_posix()
        if item.is_symlink():
            digest.update(rel.encode("utf-8"))
            digest.update(b"\0link\0")
            digest.update(os.readlink(item).encode("utf-8", "replace"))
        elif item.is_dir():
            digest.update(rel.encode("utf-8"))
            digest.update(b"\0dir\0")
        elif item.is_file():
            digest.update(rel.encode("utf-8"))
            digest.update(b"\0file\0")
            digest.update(item.read_bytes())
    return digest.hexdigest()


def discover_ssot(root: Path) -> dict[str, Path]:
    """Skill name -> directory, for every subdirectory of ``root`` holding a SKILL.md."""
    skills: dict[str, Path] = {}
    if not root.is_dir():
        return skills
    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        if entry.is_dir() and (entry / SKILL_MARKER).is_file():
            skills[entry.name] = entry
    return skills


def detect_targets(known: dict[str, str] | None = None) -> dict[str, Path]:
    """Agent name -> existing skills directory, from the built-in table only.

    A target counts as present when its directory exists; empty directories
    (like a fresh ``~/.codex/skills``) still count — "empty" is exactly the
    coverage hole this tool exists to surface.
    """
    table = known if known is not None else KNOWN_TARGETS
    found: dict[str, Path] = {}
    for name, raw in table.items():
        path = Path(raw).expanduser()
        if path.is_dir():
            found[name] = path
    return found


@dataclass(frozen=True)
class Pair:
    skill: str
    agent: str
    state: str
    detail: str = ""


@dataclass
class Report:
    ssot_root: Path
    targets: dict[str, Path]
    skills: dict[str, Path]
    pairs: list[Pair] = field(default_factory=list)
    foreign_by_agent: dict[str, list[str]] = field(default_factory=dict)

    def state_of(self, skill: str, agent: str) -> str:
        for pair in self.pairs:
            if pair.skill == skill and pair.agent == agent:
                return pair.state
        return MISSING

    def counts(self) -> dict[str, int]:
        out = {state: 0 for state in STATE_ORDER}
        for pair in self.pairs:
            out[pair.state] = out.get(pair.state, 0) + 1
        return out

    def to_json(self) -> dict[str, Any]:
        return {
            "ssot_root": str(self.ssot_root),
            "targets": {name: str(path) for name, path in self.targets.items()},
            "skills": sorted(self.skills),
            "pairs": [
                {"skill": p.skill, "agent": p.agent, "state": p.state, "detail": p.detail}
                for p in self.pairs
            ],
            "foreign_by_agent": self.foreign_by_agent,
            "counts": self.counts(),
        }


def classify_entry(entry: Path, ssot_dir: Path, ssot_hash: str) -> tuple[str, str]:
    """Classify one target-directory entry against its SSOT skill."""
    if entry.is_symlink() or _isjunction(entry):
        resolved = Path(os.path.realpath(entry))
        if not resolved.exists():
            return BROKEN, str(resolved)
        if resolved == Path(os.path.realpath(ssot_dir)):
            return LINK, ""
        return FOREIGN, f"link to {resolved}"
    # Junction fallback for Python < 3.12, where os.path.isjunction is
    # absent: a directory entry whose realpath resolves elsewhere *into
    # the SSOT* is a link. Real copies resolve to themselves, so this
    # cannot misclassify a copy.
    resolved = Path(os.path.realpath(entry))
    ssot_resolved = Path(os.path.realpath(ssot_dir))
    if resolved != entry and resolved == ssot_resolved:
        return LINK, ""
    if not entry.exists():
        return MISSING, ""
    if entry.is_dir():
        state = COPY if dir_hash(entry) == ssot_hash else DRIFT
        return state, ""
    return FOREIGN, "not a directory"


def scan(ssot_root: Path, targets: dict[str, Path] | None = None) -> Report:
    """Build the full skills × agents report. Read-only; never mutates."""
    ssot_root = Path(ssot_root).expanduser()
    targets = targets if targets is not None else detect_targets()
    skills = discover_ssot(ssot_root)
    report = Report(ssot_root=ssot_root, targets=targets, skills=skills)

    ssot_hashes = {name: dir_hash(path) for name, path in skills.items()}
    ssot_names = set(skills)

    for agent, target_dir in sorted(targets.items()):
        foreign: list[str] = []
        for name in skills:
            entry = target_dir / name
            state, detail = classify_entry(entry, skills[name], ssot_hashes[name])
            report.pairs.append(Pair(skill=name, agent=agent, state=state, detail=detail))
        for entry in sorted(target_dir.iterdir(), key=lambda p: p.name):
            if entry.name not in ssot_names and entry.name != ".system":
                foreign.append(entry.name)
        if foreign:
            report.foreign_by_agent[agent] = foreign
    return report
