# AGENTS.md

Review [MISTAKES.md](MISTAKES.md) before planning or editing code. Add an entry there after a confirmed mistake or user correction, following its entry format.

## GitHub Actions is disabled

As of 2026-12-22, these workflows are disabled to stay within the free Actions tier, with no paid usage:

- `.github/workflows/ci.yml`

No checks, scheduled jobs, deployments or releases run from them. Run tests and builds locally, and don't wait for CI.
The workflow files are unchanged. To turn them back on:

```sh
gh workflow enable ci.yml -R escaleraalcielo/skillsync
```
