from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from skillsync import config as config_module
from skillsync import links, reconcile
from skillsync.cli import main as cli_main
from skillsync.config import Config, load_config
from skillsync.reconcile import ACTION_BACKUP_LINK, ACTION_LINK, ACTION_REMOVE, build_plan
from skillsync.scan import COPY, DRIFT, LINK, MISSING, classify_entry, scan
from skillsync.state import BackupRecord, State, load_state


def _make_skill(root: Path, name: str, body: str = "hello") -> Path:
    skill = root / name
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(f"---\nname: {name}\n---\n{body}\n")
    (skill / "notes.md").write_text("notes\n")
    return skill


@pytest.fixture
def env(tmp_path: Path):
    ssot = tmp_path / "agents" / "skills"
    ssot.mkdir(parents=True)
    _make_skill(ssot, "alpha")
    _make_skill(ssot, "beta", body="beta")
    target = tmp_path / "agentA" / "skills"
    target.mkdir(parents=True)
    return ssot, target, tmp_path


@pytest.fixture
def paths(tmp_path: Path, monkeypatch):
    """Redirect all skillsync state locations into the test tmp dir."""
    state = tmp_path / "home" / ".skillsync" / "state.json"
    cfg = tmp_path / "home" / ".skillsync" / "config.json"
    backups = tmp_path / "home" / ".skillsync" / "backups"
    state.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("SKILLSYNC_STATE", str(state))
    monkeypatch.setenv("SKILLSYNC_CONFIG", str(cfg))
    monkeypatch.setenv("SKILLSYNC_BACKUP_DIR", str(backups))
    return {"state": state, "config": cfg, "backups": backups}


# ---------------------------------------------------------------------------
# config
# ---------------------------------------------------------------------------


def test_config_defaults_when_missing(tmp_path):
    cfg = load_config(tmp_path / "nope.json")
    assert cfg.disabled_agents == set()
    assert cfg.link_mode == "auto"
    assert cfg.backup_keep == 20


def test_config_roundtrip(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({
        "disabled_agents": ["codex"],
        "extra_agents": {"mine": "/tmp/x/skills"},
        "link_mode": "copy",
        "backup_keep": 3,
    }))
    cfg = load_config(p)
    assert cfg.disabled_agents == {"codex"}
    assert cfg.extra_agents == {"mine": "/tmp/x/skills"}
    assert cfg.link_mode == "copy"
    assert cfg.backup_keep == 3


def test_config_invalid_mode_raises(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"link_mode": "hardlink"}))
    with pytest.raises(ValueError):
        load_config(p)


def test_config_broken_json_falls_back_to_defaults(tmp_path):
    p = tmp_path / "config.json"
    p.write_text("{nope")
    cfg = load_config(p)
    assert cfg.link_mode == "auto"


# ---------------------------------------------------------------------------
# state
# ---------------------------------------------------------------------------


def test_state_save_load_roundtrip(tmp_path):
    p = tmp_path / "state.json"
    st = State(path=p)
    st.record_entry("agentA", "alpha", "junction", "abc123")
    st.record_backup(BackupRecord(
        id="agentA/alpha/x", skill="alpha", agent="agentA",
        path="/tmp/bk", reason="was copy", createdAt="2026-09-05T00:00:00Z",
    ))
    st.save()
    loaded = load_state(p)
    assert loaded.get_entry("agentA", "alpha")["mode"] == "junction"
    assert loaded.backups[0].id == "agentA/alpha/x"


def test_state_missing_file_is_fresh(tmp_path):
    st = load_state(tmp_path / "nope.json")
    assert st.entries == {} and st.backups == []
    assert st.path == tmp_path / "nope.json"


# ---------------------------------------------------------------------------
# links (real filesystem: junction on Windows, symlink on POSIX)
# ---------------------------------------------------------------------------


def test_create_link_auto_produces_real_link(env):
    ssot, target, _ = env
    entry = target / "alpha"
    used = links.create_link(entry, ssot / "alpha", "auto")
    assert entry.exists()
    if sys.platform == "win32":
        assert used == "junction"
    else:
        assert used == "symlink"
    state, _ = classify_entry(entry, ssot / "alpha", links.dir_hash(ssot / "alpha"))
    assert state == LINK


def test_create_link_content_visible_through_link(env):
    """The whole point: an edit in the SSOT is visible through the link."""
    ssot, target, _ = env
    entry = target / "alpha"
    links.create_link(entry, ssot / "alpha", "auto")
    before = (entry / "notes.md").read_text()
    (ssot / "alpha" / "notes.md").write_text("edited upstream\n")
    assert (entry / "notes.md").read_text() != before
    assert (entry / "notes.md").read_text() == "edited upstream\n"


def test_remove_entry_unlinks_without_touching_ssot(env):
    ssot, target, _ = env
    entry = target / "alpha"
    links.create_link(entry, ssot / "alpha", "auto")
    links.remove_entry(entry)
    assert not entry.exists()
    assert (ssot / "alpha" / "SKILL.md").exists()


def test_backup_and_restore_roundtrip(env):
    ssot, target, tmp = env
    entry = target / "alpha"
    shutil.copytree(ssot / "alpha", entry)
    (entry / "notes.md").write_text("local edit\n")
    backup_root = tmp / "backups"
    dest = links.backup_entry(entry, "alpha", backup_root)
    assert not entry.exists()
    assert (dest / "notes.md").read_text() == "local edit\n"
    # restore puts the copy back byte-for-byte
    shutil.move(str(dest), str(entry))
    assert (entry / "notes.md").read_text() == "local edit\n"


def test_prune_backups_keeps_newest(env, tmp_path):
    _, _, tmp = env
    backup_root = tmp / "backups"
    for i in range(5):
        d = backup_root / "alpha" / f"2026090{i}T000000Z"
        d.mkdir(parents=True)
        (d / "x").write_text(str(i))
    removed = links.prune_backups(backup_root, "alpha", keep=2)
    assert len(removed) == 3
    remaining = sorted(p.name for p in (backup_root / "alpha").iterdir())
    assert remaining == ["20260903T000000Z", "20260904T000000Z"]


# ---------------------------------------------------------------------------
# reconcile
# ---------------------------------------------------------------------------


def _report_for(env, copies=None):
    ssot, target, _ = env
    for name in copies or []:
        shutil.copytree(ssot / name, target / name)
    return scan(ssot, {"agentA": target})


def _fresh_state(tmp_path):
    return State(path=tmp_path / "state.json")


def test_build_plan_actions(env, tmp_path):
    ssot, target, _ = env
    shutil.copytree(ssot / "alpha", target / "alpha")  # copy
    (target / "alpha" / "notes.md").write_text("edited\n")  # -> drift
    report = _report_for(env)
    plan = build_plan(report, _fresh_state(tmp_path), Config())
    by_skill = {a.skill: a for a in plan}
    assert by_skill["alpha"].action == ACTION_BACKUP_LINK
    assert by_skill["beta"].action == ACTION_LINK


def test_build_plan_respects_disabled_agent(env, tmp_path):
    report = _report_for(env)
    cfg = Config(disabled_agents={"agentA"})
    assert build_plan(report, _fresh_state(tmp_path), cfg) == []


def test_build_plan_agent_and_skill_filters(env, tmp_path):
    report = _report_for(env)
    plan = build_plan(
        report, _fresh_state(tmp_path), Config(),
        agents=["agentA"], only_skill="beta",
    )
    assert [a.skill for a in plan] == ["beta"]


def test_apply_plan_is_idempotent(env, tmp_path, capsys):
    ssot, target, tmp = env
    report = _report_for(env)
    state = _fresh_state(tmp / "s.json")
    cfg = Config()
    plan = build_plan(report, state, cfg)
    reconcile.apply_plan(plan, report, state, cfg, backup_dir=tmp / "bk", log=None)
    state.save()

    report2 = scan(ssot, {"agentA": target})
    assert all(
        report2.state_of(s, "agentA") == LINK for s in ("alpha", "beta")
    )
    plan2 = build_plan(report2, load_state(tmp / "s.json"), cfg)
    assert plan2 == []


def test_apply_plan_backup_then_link_preserves_local_edits(env, tmp_path):
    ssot, target, tmp = env
    shutil.copytree(ssot / "alpha", target / "alpha")
    (target / "alpha" / "notes.md").write_text("precious local edit\n")
    report = _report_for(env)
    state = _fresh_state(tmp / "s.json")
    cfg = Config()
    plan = build_plan(report, state, cfg)
    reconcile.apply_plan(plan, report, state, cfg, backup_dir=tmp / "bk", log=None)
    # entry is now a link to the SSOT...
    assert classify_entry(target / "alpha", ssot / "alpha", links.dir_hash(ssot / "alpha"))[0] == LINK
    # ...and the local edit is safe in the backup
    backups = list((tmp / "bk" / "alpha").iterdir())
    assert len(backups) == 1
    assert (backups[0] / "notes.md").read_text() == "precious local edit\n"
    # backup is recorded in state for `restore`
    assert state.backups and state.backups[0].skill == "alpha"


def test_apply_plan_never_touches_foreign(env, tmp_path):
    ssot, target, _ = env
    foreign = target / "agent-native"
    foreign.mkdir()
    (foreign / "SKILL.md").write_text("native\n")
    report = _report_for(env)
    state = _fresh_state(tmp_path / "s.json")
    cfg = Config()
    plan = build_plan(report, state, cfg)
    assert all(a.skill != "agent-native" for a in plan)
    reconcile.apply_plan(plan, report, state, cfg, backup_dir=tmp_path / "bk", log=None)
    assert foreign.exists() and (foreign / "SKILL.md").exists()


def test_apply_plan_repairs_broken_link(env, tmp_path):
    ssot, target, tmp = env
    entry = target / "alpha"
    links.create_link(entry, ssot / "alpha", "auto")
    # break it: SSOT skill deleted and recreated under the same name
    shutil.rmtree(ssot / "alpha")
    _make_skill(ssot, "alpha", body="recreated")
    report = _report_for(env)
    plan = build_plan(report, _fresh_state(tmp / "s.json"), Config())
    # after SSOT recreation the entry may classify as link (resolves again)
    # or broken/copy depending on platform; assert the outcome instead:
    reconcile.apply_plan(plan, report, _fresh_state(tmp / "s2.json"), Config(),
                         backup_dir=tmp / "bk", log=None)
    report2 = scan(ssot, {"agentA": target})
    assert report2.state_of("alpha", "agentA") == LINK


# ---------------------------------------------------------------------------
# CLI: sync end-to-end with redirected paths
# ---------------------------------------------------------------------------


def test_cli_sync_dry_run_touches_nothing(env, paths, capsys):
    ssot, target, tmp = env
    shutil.copytree(ssot / "alpha", target / "alpha")
    (target / "alpha" / "notes.md").write_text("edited\n")
    code = cli_main([
        "sync", "--root", str(ssot),
        "--agent", "agentA-does-not-exist",  # no targets -> no plan
    ])
    assert code == 0

    # real dry run: point config at nothing detected except via extra agents
    paths["config"].write_text(json.dumps({
        "extra_agents": {"agentA": str(target)},
    }))
    code = cli_main(["sync", "--root", str(ssot), "--agent", "agentA", "--dry-run"])
    assert code == 0
    out = capsys.readouterr().out
    assert "backup+link" in out
    assert (target / "alpha").is_dir() and not (target / "alpha").is_symlink()


def test_cli_sync_full_roundtrip(env, paths, capsys):
    ssot, target, tmp = env
    shutil.copytree(ssot / "alpha", target / "alpha")
    (target / "alpha" / "notes.md").write_text("edited\n")
    paths["config"].write_text(json.dumps({"extra_agents": {"agentA": str(target)}}))

    code = cli_main(["sync", "--root", str(ssot), "--agent", "agentA"])
    assert code == 0, capsys.readouterr()
    out = capsys.readouterr().out
    assert "2 linked" in out and "1 backed up" in out
    assert scan(ssot, {"agentA": target}).state_of("alpha", "agentA") == LINK

    # second run is a no-op
    code = cli_main(["sync", "--root", str(ssot), "--agent", "agentA"])
    assert code == 0
    assert "nothing to do" in capsys.readouterr().out

    # state file records the entries
    st = load_state(paths["state"])
    assert st.get_entry("agentA", "alpha")["mode"] in ("junction", "symlink")


def test_cli_sync_disabled_agent_never_touched(env, paths, capsys):
    ssot, target, _ = env
    paths["config"].write_text(json.dumps({
        "extra_agents": {"agentA": str(target)},
        "disabled_agents": ["agentA"],
    }))
    code = cli_main(["sync", "--root", str(ssot), "--agent", "agentA"])
    assert code == 0
    assert "nothing to do" in capsys.readouterr().out
    assert list(target.iterdir()) == []


def test_cli_unlink_force_backs_up(env, paths, capsys):
    ssot, target, _ = env
    shutil.copytree(ssot / "alpha", target / "alpha")
    paths["config"].write_text(json.dumps({"extra_agents": {"agentA": str(target)}}))
    code = cli_main(["unlink", "alpha", "--agent", "agentA"])
    assert code == 1  # refuses without --force
    code = cli_main(["unlink", "alpha", "--agent", "agentA", "--force"])
    assert code == 0
    assert not (target / "alpha").exists()
    # restorable
    code = cli_main(["restore", "--list"])
    assert code == 0
    out = capsys.readouterr().out
    assert "agentA/alpha" in out


def test_cli_status_json_provenance(env, paths, capsys):
    ssot, _, _ = env
    # fake lockfile next to the SSOT root
    (ssot.parent / ".skill-lock.json").write_text(json.dumps({
        "version": 3,
        "skills": {"alpha": {"source": "someone/alpha-repo", "skillFolderHash": "x"}},
    }))
    code = cli_main(["status", "--root", str(ssot), "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["provenance"]["alpha"] == "someone/alpha-repo"


def test_cli_drift_reports_ssot_changed(env, paths, capsys):
    ssot, _, _ = env
    (ssot.parent / ".skill-lock.json").write_text(json.dumps({
        "version": 3,
        "skills": {"alpha": {"source": "s", "skillFolderHash": "0" * 40}},
    }))
    code = cli_main(["drift", "--root", str(ssot)])
    assert code == 0
    assert "ssot-changed: alpha" in capsys.readouterr().out
