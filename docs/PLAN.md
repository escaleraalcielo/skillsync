# skillsync — design plan

Version: draft 1 (2026-09-05). This is the design spec; implementation
status is tracked in the README commands table.

## Problem statement

`npx skills` (Vercel) established a working pattern for AI-agent
skills: one shared library at `~/.agents/skills/`, an installer that
fetches skills from GitHub, and a lockfile (`~/.agents/.skill-lock.json`)
recording provenance. What the ecosystem lacks is lifecycle management
*after* install:

1. **No per-agent link record.** The lockfile stores `source`,
   `sourceType`, `skillPath`, `skillFolderHash`, timestamps — but not
   which agent directories a skill was linked into. The installer's
   agent picker (`lastSelectedAgents`) is a one-shot UI memory, not
   state.
2. **Mixed install modes rot.** Real-world `~/.claude/skills/` on a
   daily-use Windows machine mixes symlinks and real copies. Copies
   silently diverge on the next upstream update.
3. **Coverage is invisible.** Nothing answers "which of my agents can
   see which skills?" On the same machine: Codex's skills directory
   empty, most of the library unlinked anywhere.
4. **No drift detection or restore.** Agents edit skill files
   in place during sessions; nothing diffs, flags, or restores.
5. **Windows link fragility.** Symlinks need privileges; junctions do
   not. Tools that assume POSIX symlinks either fail or silently copy.

cc-switch solves a slice of this (install from GitHub/ZIP, symlink +
copy modes, 20 backups) but is a Tauri GUI scoped to its own skills
root. `skillsync` is the small, scriptable, GUI-free counterpart for
any agent directory.

## Non-goals

- **Not a registry.** Discovery and download stay with `npx skills`
  and skills.sh. No network access in v1 at all.
- **Not an agent.** No SKILL.md authoring, no skill execution.
- **Not Claude-Code-specific.** Target list is data, not code.
- **No daemon.** `sync` is a command, not a watcher. (A `--watch`
  mode is a possible later phase, not a design constraint.)

## Core model

### Source of truth (SSOT)

`~/.agents/skills/` — every immediate subdirectory containing a
`SKILL.md` is a managed skill. This is the directory `npx skills`
already maintains, so adopting it means zero migration for existing
users. Config can point at a different root (repo-local skill sets,
shared network drives).

### Targets

An agent target is `{name, path, mode}` where `path` is the agent's
skills directory and `mode` is the preferred link mechanism
(`junction` | `symlink` | `copy`). Known targets ship as built-in
data; anything with an existing directory on disk is auto-detected;
`config.json` overrides everything.

Built-in table (v1, extendable):

| name        | path                          |
| ----------- | ----------------------------- |
| claude-code | `~/.claude/skills`            |
| codex       | `~/.codex/skills`             |
| zcode       | `~/.zcode/skills`             |
| opencode    | `~/.config/opencode/skills`   |
| gemini-cli  | `~/.gemini/skills`            |
| cursor      | `~/.cursor/skills`            |

Auto-detection adds any `~/.*/skills` directory that exists and is not
already known (surfaced in `status` as a target suggestion, never
touched without opt-in).

### Entry states

For each `(skill, target)` pair, `status` computes one of:

| State      | Meaning                                                              |
| ---------- | -------------------------------------------------------------------- |
| `link`     | Entry resolves (symlink or junction) into the SSOT skill directory.   |
| `copy`     | Real directory, content hash equals the SSOT hash.                    |
| `drift`    | Real directory, content hash differs from SSOT. Needs attention.      |
| `missing`  | SSOT skill absent from this target.                                   |
| `foreign`  | Entry in the target that is not an SSOT skill (agent-native skill).   |
| `broken`   | Link whose target no longer exists.                                   |

`foreign` entries are reported, never touched — agents like ZCode
manage their own built-in skills.

### State file

`~/.skillsync/state.json` records what skillsync itself did, so
`sync` can distinguish "copy installed by skillsync in copy-fallback
mode" (fine) from "copy installed by someone else" (drift risk):

```json
{
  "version": 1,
  "entries": {
    "codex/computer-use": {
      "mode": "junction",
      "installedAt": "2026-09-05T12:00:00Z",
      "ssotHash": "f0561c41..."
    }
  },
  "backups": [
    {"skill": "browseros-neo", "agent": "claude-code",
     "path": "~/.skillsync/backups/claude-code/browseros-neo.20260905T120000Z",
     "reason": "convert copy to junction"}
  ]
}
```

Backups default to keeping the 20 most recent per target (cc-switch's
retention policy), configurable.

### Link creation

`create_link(target, skill)` tries in order: junction (Windows —
`mklink /J` via subprocess; no privileges), symlink
(`os.symlink(..., target_is_directory=True)`; POSIX always, Windows
only in developer mode), copy (last resort, always works, recorded in
state). The chosen mode is stored so later `status` runs can tell a
deliberate copy from drift.

Relative vs absolute: links are absolute for v0/v1 (matching what
`npx skills` already writes on this machine); relative links are a
possible refinement for portable homes.

## Commands

### `status` (v0 — implemented)

Read-only scan. No state file required. Prints the skills × agents
matrix, per-target summaries, and suggestions (drifted copies, missing
coverage, unknown agents detected). Exit code 0 even when drift exists
— status is a report, not a gate. `--json` for scripting.

### `sync` (v1)

Reconcile targets toward: every SSOT skill linked into every enabled
target. Steps per defect, in order:

1. `drift` — back up the drifted copy, replace with a link, report the
   diff summary (`git diff --no-index` if available, else count of
   changed files). Never silently overwrite: the backup line is printed
   with its restore path.
2. `copy` (unmanaged) — same as drift: convert to link with backup.
3. `missing` — create link (target's preferred mode).
4. `broken` — remove the dead link, then create a fresh one.

`sync` is idempotent: running it twice changes nothing the second
time. `--dry-run` prints the plan without touching anything.
`--only <skill> --agent <name>` scopes the run. Agents can be disabled
in config so `sync` never touches them (Codex opt-in is a config
line, not a surprise).

### `drift` (v1)

Recompute SSOT hashes and compare against every `link` target's
resolved content and every managed `copy`. Reports divergence sources:
agent edited the SSOT copy in place (all agents see the edit — usually
fine), or a target's copy aged out (needs `sync`). `--json` for CI use.

### `link` / `unlink` (v1)

Explicit single-pair operations with the same backup semantics as
`sync`. `unlink` refuses to delete real directories that contain
content not present in the SSOT unless `--force` (which backs up
first).

### `restore` (v1)

List or restore backups by id. Restores go back as copies (safe), with
a hint to re-run `sync` if a link is wanted.

### `.skill-lock.json` bridge (v1)

`skillsync status --from-lock` (and implicitly in `sync --plan`)
reads `~/.agents/.skill-lock.json` to annotate the matrix with
provenance (`source: stablyai/orca`) and `skillFolderHash` comparison:
if the lockfile hash differs from the current SSOT hash, the skill has
been updated (or edited) since install — surfaced as `ssot-changed`.
skillsync never writes the lockfile; that stays npx-skills-owned.

## Windows specifics

- Junctions via `subprocess.run(["cmd", "/c", "mklink", "/J", link,
  target])` — no admin, no developer mode. Python's `os.path.isjunction`
  (3.12+) identifies them; 3.11 falls back to `os.path.realpath`.
- `os.readlink` works on junctions only from Python 3.8+ on Windows via
  `os.readlink`'s special-casing — v0 avoids readlink entirely and uses
  `os.path.realpath` equality, which handles symlinks, junctions, and
  short-path aliases uniformly.
- Path length: skill dirs are shallow; no long-path handling planned.
- All paths stored in state as expanded absolute POSIX-style for
  display, native for operations.

## Test plan

Unit (offline, `tmp_path`-based):

1. SSOT discovery finds only directories containing `SKILL.md`.
2. Entry-state classification: link / junction-realpath / identical
   copy / diverged copy / missing / foreign / broken.
3. `realpath` equality classifies junction-style entries as `link` on
   all platforms (test uses real symlinks on POSIX; on Windows CI the
   junction path).
4. Hashing: stable across re-runs, order-independent, ignores nothing
   in v1 (whole-dir hash).
5. `status --json` schema stability.
6. `sync` plan on a fixture with one of each defect: expected action
   list, `--dry-run` touches nothing.
7. Backup-restore round trip: convert-with-backup then restore
   yields the original bytes.
8. Lockfile bridge: annotation and `ssot-changed` detection from a
   fixture lockfile.
9. Config: disabled target never appears in a plan.
10. Idempotency: `sync` twice ⇒ second run is a no-op.

Integration (this machine, manual smoke): `skillsync status` on the
author's real `~/.agents/skills` must classify the known
`browseros-neo` copy in `~/.claude/skills` as `copy`, the four
symlinks as `link`, and `~/.codex/skills` as all `missing`.

## Phases

1. **v0 (this scaffold)** — read-only `status`, SSOT + target
   discovery, entry-state classification, JSON output. Done when the
   real-machine smoke test passes.
2. **v1** — `sync`, `drift`, `link`/`unlink`, `restore`, state file,
   backups, lockfile bridge, config file, full test suite.
3. **v1.5** — `sync --watch` (polling, no filesystem events dep),
   `import` for cc-switch skill roots, CI on GitHub Actions
   (Windows + macOS + Linux matrix — the junction code path needs
   Windows CI from day one).
4. **v2 (ideas)** — `npx skills add` passthrough with automatic
   target selection from config; per-skill agent allowlists;
   team share format (git repo of SSOT + manifest).

## Open questions

- PyPI name availability for `skillsync` (check before publishing;
  the import name and repo name do not have to match the PyPI name).
- Should `sync` default to all known targets or only auto-detected
  ones? Leaning: auto-detected + explicitly enabled in config;
  `codex` stays untouched until the user opts in.
- Does Gemini CLI have a skills directory convention yet? Verify
  before shipping the built-in table.
