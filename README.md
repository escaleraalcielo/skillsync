# skillsync

One skill library, every agent. `skillsync` keeps AI-agent skill
directories consistent across the agents installed on a machine —
Claude Code, Codex, ZCode, and friends — by treating one directory as
the source of truth and managing what each agent's skills directory
actually contains: a link, a copy, something diverged, or nothing.

It complements [`npx skills`](https://skills.sh) (Vercel's open agent
skills installer) rather than replacing it: `npx skills` discovers and
downloads skills into `~/.agents/skills/` and records them in
`~/.agents/.skill-lock.json`. What it does not do is keep an eye on
what happens next — which agents can see each skill, whether a link
was replaced by a stale copy, or whether an agent directory drifted.
`skillsync` is that watch-and-reconcile layer.

## Why

On a real Windows machine with `npx skills` in daily use we found:

- `~/.claude/skills/` contained a **mix of symlinks and real copies**;
  the copy tracked the source of truth only by luck, and would go
  stale silently on the next `npx skills update`.
- `~/.codex/skills/` was **empty** even though Codex was selected as a
  target in the installer's agent picker.
- Roughly two thirds of the skills in the shared library were not
  visible to any agent at all, with no command to see that.
- The lockfile records where a skill came from, but **not which agents
  it is linked into** — so nothing can reason about per-agent state.

These are exactly the failure modes a sync layer exists for.

## Install (planned)

```bash
py -3.11 -m pip install --user -e .
```

Python 3.11+, standard library only. No telemetry.

## Commands (planned)

| Command | What it does |
| --- | --- |
| `skillsync status` | Skills × agents matrix: `link` / `copy` / `drift` / `missing` / `foreign`, with a summary. **Implemented (read-only v0).** |
| `skillsync sync` | Reconcile: link what's missing, convert copies to links (backing up first), report drift. Planned. |
| `skillsync drift` | Hash-compare every link/copy against the source of truth. Planned. |
| `skillsync link <skill> --agent <name>` / `unlink` | Explicit per-skill, per-agent control. Planned. |
| `skillsync restore <skill>` | Restore a backed-up copy. Planned. |

State lives in `~/.skillsync/state.json`; configuration in
`~/.skillsync/config.json` (agent target list, link mode). The v0
`status` command is fully read-only and needs no state file.

## Link strategy (Windows-first)

Real symlinks on Windows need developer mode or administrator rights.
`skillsync` therefore prefers, in order: **junction** (directory
junction — no privileges needed, transparent to every agent),
**symlink** where the platform allows, **copy** as the explicit
fallback — and records which mode it used, so `status` can tell a
managed copy from drift.

## Design and roadmap

See [`docs/PLAN.md`](docs/PLAN.md) for the full design: discovery
rules, the state schema, reconciliation semantics, the
`.skill-lock.json` bridge, test plan, and phased roadmap.

## Status

v0 scaffold: read-only `skillsync status` works. Everything else is
planned, not built.
