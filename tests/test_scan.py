from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from skillsync import scan as scan_module
from skillsync.scan import (
    BROKEN,
    COPY,
    DRIFT,
    FOREIGN,
    LINK,
    MISSING,
    classify_entry,
    dir_hash,
    discover_ssot,
)


def _make_skill(root: Path, name: str, body: str = "hello") -> Path:
    skill = root / name
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(f"---\nname: {name}\n---\n{body}\n")
    (skill / "refs.md").write_text("reference notes\n")
    return skill


@pytest.fixture
def env(tmp_path: Path):
    ssot = tmp_path / "agents" / "skills"
    ssot.mkdir(parents=True)
    _make_skill(ssot, "alpha")
    _make_skill(ssot, "beta", body="beta body")
    targets = {
        "linked": tmp_path / "agents-linked" / "skills",
        "copied": tmp_path / "agents-copied" / "skills",
        "empty": tmp_path / "agents-empty" / "skills",
    }
    for t in targets.values():
        t.mkdir(parents=True)
    return ssot, targets


def test_discover_ssot_only_counts_dirs_with_skill_marker(env):
    ssot, _ = env
    (ssot / "not-a-skill").mkdir()  # no SKILL.md
    skills = discover_ssot(ssot)
    assert set(skills) == {"alpha", "beta"}


def test_discover_ssot_missing_root_is_empty(tmp_path):
    assert discover_ssot(tmp_path / "nope") == {}


def test_dir_hash_is_stable_and_content_sensitive(env):
    ssot, _ = env
    alpha = ssot / "alpha"
    h1 = dir_hash(alpha)
    h2 = dir_hash(alpha)
    (alpha / "refs.md").write_text("changed\n")
    h3 = dir_hash(alpha)
    assert h1 == h2
    assert h1 != h3


def test_classify_link_symlink(env):
    ssot, targets = env
    target = targets["linked"]
    if not hasattr(os, "symlink"):
        pytest.skip("no symlink support")
    try:
        (target / "alpha").symlink_to(ssot / "alpha", target_is_directory=True)
    except OSError:
        pytest.skip("symlink requires privileges on this platform")
    state, _ = classify_entry(target / "alpha", ssot / "alpha", dir_hash(ssot / "alpha"))
    assert state == LINK


def test_classify_copy_and_drift(env):
    ssot, targets = env
    copied = targets["copied"] / "alpha"
    import shutil

    shutil.copytree(ssot / "alpha", copied)
    state, _ = classify_entry(copied, ssot / "alpha", dir_hash(ssot / "alpha"))
    assert state == COPY

    (copied / "refs.md").write_text("locally edited\n")
    state, _ = classify_entry(copied, ssot / "alpha", dir_hash(ssot / "alpha"))
    assert state == DRIFT


def test_classify_missing_and_broken(env):
    ssot, targets = env
    target = targets["empty"]
    state, _ = classify_entry(target / "alpha", ssot / "alpha", dir_hash(ssot / "alpha"))
    assert state == MISSING

    if hasattr(os, "symlink"):
        dangling = targets["linked"] / "ghost"
        try:
            dangling.symlink_to(ssot / "deleted-skill", target_is_directory=True)
        except OSError:
            pass
        else:
            state, _ = classify_entry(dangling, ssot / "alpha", dir_hash(ssot / "alpha"))
            assert state == BROKEN


def test_scan_full_matrix(env):
    ssot, targets = env
    import shutil

    # linked agent: one link, one missing
    if hasattr(os, "symlink"):
        try:
            (targets["linked"] / "alpha").symlink_to(ssot / "alpha", target_is_directory=True)
        except OSError:
            pass
    # copied agent: identical copy of alpha, diverged copy of beta, one foreign
    shutil.copytree(ssot / "alpha", targets["copied"] / "alpha")
    shutil.copytree(ssot / "beta", targets["copied"] / "beta")
    (targets["copied"] / "beta" / "refs.md").write_text("diverged\n")
    (targets["copied"] / "agent-native").mkdir()
    (targets["copied"] / "agent-native" / "SKILL.md").write_text("native\n")

    report = scan_module.scan(ssot, targets)

    assert report.state_of("alpha", "empty") == MISSING
    assert report.state_of("alpha", "copied") == COPY
    assert report.state_of("beta", "copied") == DRIFT
    assert report.foreign_by_agent.get("copied") == ["agent-native"]
    if hasattr(os, "symlink") and (targets["linked"] / "alpha").exists():
        assert report.state_of("alpha", "linked") == LINK
    assert report.state_of("beta", "empty") == MISSING


def test_scan_json_shape(env):
    ssot, targets = env
    import shutil

    shutil.copytree(ssot / "alpha", targets["copied"] / "alpha")
    report = scan_module.scan(ssot, targets)
    payload = report.to_json()
    assert payload["ssot_root"] == str(ssot)
    assert sorted(payload["targets"]) == ["copied", "empty", "linked"]
    assert sorted(payload["skills"]) == ["alpha", "beta"]
    assert all(set(p) == {"skill", "agent", "state", "detail"} for p in payload["pairs"])
    assert payload["counts"]["copy"] == 1
    assert payload["counts"]["missing"] >= 1


def test_realpath_equality_covers_junction_semantics(env, monkeypatch, tmp_path):
    """A junction-style entry is detected without os.readlink: realpath of the
    entry equals realpath of the SSOT dir. We simulate by pointing realpath at
    the SSOT for the entry path (what mklink /J produces on Windows)."""
    ssot, targets = env
    entry = targets["linked"] / "alpha"
    entry.mkdir()
    real_ssot = os.path.realpath(ssot / "alpha")
    original_realpath = os.path.realpath
    monkeypatch.setattr(
        scan_module.os.path,
        "realpath",
        lambda p, **kw: real_ssot if Path(p) == entry else original_realpath(p),
    )
    state, _ = classify_entry(entry, ssot / "alpha", dir_hash(ssot / "alpha"))
    assert state == LINK
