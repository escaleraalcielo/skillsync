# MISTAKES.md

Review relevant entries before planning or editing code.
Add an entry after a confirmed mistake or user correction.
Keep entries short, specific, and project-related.
Merge repeated mistakes instead of creating duplicates.
Do not record transient tool failures or unverified guesses.

## Entry format

### [YYYY-MM-DD] [Short title]
**Mistake:** [What the agent did wrong]
**Root cause:** [Why the decision failed]
**Prevention:** [The rule to apply next time]
**Verification:** [How to confirm the mistake was avoided]

---

## Entries

### [2026-09-05] Import shadowed module with same-named function
**Mistake:** `tests/test_scan.py` did `from skillsync import scan` (module) and also `from skillsync.scan import ..., scan` (function); the function binding won, so `scan.classify_entry` raised `AttributeError`.
**Root cause:** `skillsync/scan.py` exports a function named `scan` — the same name as its module.
**Prevention:** When a module and its function share a name, import the module under an alias (`from skillsync import scan as scan_module`) or rename the function (e.g. `scan_report`).
**Verification:** `python -m pytest tests/` green with no `AttributeError`; no test imports the same name twice.

### [2026-09-05] Unscoped `sync` in a CLI test wrote links into real agent directories
**Mistake:** `test_cli_sync_full_roundtrip` called `skillsync sync --root <tmp>` without `--agent`, so the plan fanned out over the real detected agents (claude-code, codex, opencode, zcode) and linked temp skills into them; the links broke when pytest's temp dir was deleted and had to be removed by hand.
**Root cause:** `sync` targets every detected, enabled agent by design; a non-default `--root` narrows the source, not the blast radius.
**Prevention:** Always scope `sync` in tests (`--agent`, `--only`). Never assume a custom `--root` limits targets. The `--yes` guard on unscoped non-default-root `sync` now enforces this at the CLI.
**Verification:** CLI tests pass `--agent agentA`; `sync --root <non-default>` without scope exits 1; real `~/.claude/skills` and friends contain no `alpha`/`beta` test artifacts.

### [2026-09-05] Trusted local-green as proof of cross-platform correctness
**Mistake:** Two consecutive CI failures after local success: the workflow installed the package but not pytest (exit 127), then `remove_entry` used `os.rmdir` on POSIX directory-symlinks (`NotADirectoryError` on Linux/macOS).
**Root cause:** Development happens on Windows only. Windows junctions are not symlinks and `rmdir` unlinks them, so the check-order bug is invisible locally; the missing CI dependency had no local counterpart either.
**Prevention:** The 3-OS CI matrix is the only cross-platform gate — a link-related change is not done until the ubuntu/macos jobs are green. Keep the test runner in the CI install step.
**Verification:** All 6 matrix jobs green (run 34004451240); `is_symlink()` is checked before `is_dir()` in `remove_entry`.
