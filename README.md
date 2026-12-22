# skillsync

[![CI](https://github.com/escaleraalcielo/skillsync/actions/workflows/ci.yml/badge.svg)](https://github.com/escaleraalcielo/skillsync/actions/workflows/ci.yml)

One skill library, every agent. `skillsync` keeps AI-agent skill
directories consistent across the agents installed on a machine —
Claude Code, Codex, ZCode, OpenCode, and friends — by treating one
directory as the source of truth and managing what each agent's skills
directory actually contains: a link, a copy, something diverged, or
nothing.

It complements [`npx skills`](https://skills.sh) (Vercel's open agent
skills installer) rather than replacing it: `npx skills` discovers and
downloads skills into `~/.agents/skills/` and records them in
`~/.agents/.skill-lock.json`. What it does not do is keep an eye on
what happens next — which agents can see each skill, whether a link
was replaced by a stale copy, or whether an agent directory drifted.
`skillsync` is that watch-and-reconcile layer.

## Why

On a real Windows machine with `npx skills` in daily use we found:

- `~/.claude/skills/` contained a **mix of junctions and real copies**;
  the copy would go stale silently on the next `npx skills update`.
- `~/.codex/skills/` was **empty** even though Codex was selected as a
  target in the installer's agent picker.
- Most of the shared library was not visible to any agent at all, with
  no command to see that.
- The lockfile records where a skill came from, but **not which agents
  it is linked into** — so nothing could reason about per-agent state.

These are exactly the failure modes a sync layer exists for. The first
`browseros-neo` copy in `~/.claude/skills` was converted to a junction
by skillsync during development — with an automatic backup — and the
fix is how the tool works in general.

## Install

```bash
pip install --user -e .
```

Python 3.11+, standard library only. No telemetry, no network access.

## Commands

| Command | What it does |
| --- | --- |
| `skillsync status` | Skills × agents matrix: `L` link / `C` copy / `D` drift / `M` missing / `X` broken / `F` foreign, plus provenance from `.skill-lock.json`, foreign entries, and unscanned-target suggestions. `--json` for scripting. |
| `skillsync sync` | Reconcile: link missing skills, back up + convert copies and drift, repair broken links. `--dry-run`, `--agent NAME` (repeatable), `--only SKILL`. |
| `skillsync drift` | Report diverged copies and SSOT skills changed since install (via the lockfile hashes). |
| `skillsync link <skill> --agent <name>` | Link one skill into one target (`--mode auto\|junction\|symlink\|copy`). |
| `skillsync unlink <skill> --agent <name>` | Remove one skill from one target (`--force` backs up real dirs first). |
| `skillsync restore [--list \| <id>]` | List the backup ledger or put a backed-up copy back. |

Every mutation backs up real directories to `~/.skillsync/backups/`
before touching them and records what it did in
`~/.skillsync/state.json`, so every change is reversible. `sync`
refuses a non-default `--root` across all agents without `--agent`
scope or `--yes`, so a stray root can never fan a plan over your real
agents.

## Example

```
$ skillsync status
skill            claude-code   codex         opencode      zcode
--------------------------------------------------------------------
browseros-neo    C             M             C             M
computer-use     L             M             M             L
find-skills      L             M             M             M
...

19 skills × 4 agents — 7 link, 2 copy, 67 missing
SSOT: C:\Users\daniel\.agents\skills
foreign in zcode: imagegen, openai-docs, plugin-creator, review-agent, +2 more

$ skillsync sync --agent claude-code --only browseros-neo
plan: 1 action(s)
  backup+link   claude-code/browseros-neo (copy)
applied: 1 linked, 1 backed up, 0 removed
```

## Link strategy (Windows-first)

Real symlinks on Windows need developer mode or administrator rights.
`skillsync` therefore prefers, in order: **junction** (directory
junction via `mklink /J` — no privileges, transparent to every agent),
**symlink** where the platform allows, **copy** as the explicit
fallback — and records which mode it used, so `status` can tell a
managed copy from drift. Link detection itself never calls
`readlink`: symlinks and junctions both satisfy realpath equality with
the source of truth, which also covers Python 3.11 on Windows where
`os.path.isjunction` does not exist.

## Configuration (optional)

`~/.skillsync/config.json`:

```json
{
  "disabled_agents": ["codex"],
  "extra_agents": {"my-agent": "C:/path/to/skills"},
  "link_mode": "auto",
  "backup_keep": 20
}
```

Unknown agents are never touched: `sync` operates on detected
built-in targets plus `extra_agents`, minus `disabled_agents`.

## Design and roadmap

See [`docs/PLAN.md`](docs/PLAN.md) for the full design: discovery
rules, the state schema, reconciliation semantics, the
`.skill-lock.json` bridge, test plan, and phased roadmap.

## Status

v1: all six commands implemented and tested — unit suite (offline,
cross-platform in CI on Linux/macOS/Windows), a real-filesystem
end-to-end run (junction creation, propagation, idempotency, backup +
restore roundtrip), and a live conversion on the author's machine.

## GitHub Actions is disabled

As of 2026-12-22, these workflows are disabled to stay within the free Actions tier, with no paid usage:

- `.github/workflows/ci.yml`

No checks, scheduled jobs, deployments or releases run from them. Run tests and builds locally, and don't wait for CI.
The workflow files are unchanged. To turn them back on:

```sh
gh workflow enable ci.yml -R escaleraalcielo/skillsync
```
