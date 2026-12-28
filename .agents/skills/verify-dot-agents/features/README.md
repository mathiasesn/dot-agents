# dot-agents verification map

This directory is the maintained source for verifying what `./sync.sh` installs. Read this index, then the feature file.

## Baseline preconditions

- Run from the repo root of a clean checkout or export, as [SKILL.md](../SKILL.md) says.
- Never run `./sync.sh` against your own home or in a checkout you work in: only the helper's scratch copy.

## Driving conventions

- The helper is the harness: one command runs every step in order from a fresh state. There are no per-step commands.
- Paths are written relative to the scratch roots: `$REPO`, `$HOME`, `$CLAUDE_CONFIG_DIR`, `$CODEX_HOME`, `$PI_CODING_AGENT_DIR`, `$DOT_AGENTS_BLOCKLIST`. The last four are siblings, not inside `$HOME`.

## Proof and skip reporting

- Proof is the filesystem after the wrapper ran, not its exit code or output alone.
- Each feature ID is `works`, `broken` or `not tested`. Do not report a `not tested` ID as verified through another one.
- The focused tests below add to the live run. They never replace it.

## Feature entry contract

Each feature file has an H1 with one paragraph, then exactly four H2s: `Sub-features`, `How to get to it (user POV)`, `Driving it with verify.py` (starting with `Preconditions:`) and `Gotchas`.

## Features

- [Install lifecycle](./install.md): preview, install, repeat, add, prune and preflight failure.

## Which check for which change

Run these from the repo root, in addition to the helper. Each runs in an empty environment with a temporary HOME, so no blocklist or config override of yours is inherited. They execute repo code on the host: for another author's PR, run them in the runner from [SKILL.md](../SKILL.md#another-authors-pr) or not at all.

Backups and linked parents:

```bash
env -i PATH="$PATH" HOME="$(mktemp -d)" GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null PYTHONDONTWRITEBYTECODE=1 UV_PYTHON_INSTALL_DIR="$(uv python dir)" uv run --offline --no-config --no-project python scripts/test_sync.py SyncTest.test_backups_outside_home_do_not_collide SyncTest.test_symlinked_parents_preserve_sources
```

Moving the repo and keeping what you own (covers Pi only, not every harness):

```bash
env -i PATH="$PATH" HOME="$(mktemp -d)" GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null PYTHONDONTWRITEBYTECODE=1 UV_PYTHON_INSTALL_DIR="$(uv python dir)" uv run --offline --no-config --no-project python scripts/test_sync.py SyncTest.test_pi_repairs_links_after_repo_moves SyncTest.test_pi_preserves_custom_paths
```

Preflight and wiring:

```bash
env -i PATH="$PATH" HOME="$(mktemp -d)" GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null PYTHONDONTWRITEBYTECODE=1 UV_PYTHON_INSTALL_DIR="$(uv python dir)" uv run --offline --no-config --no-project python scripts/test_sync.py SyncTest.test_bad_json_aborts_before_any_write SyncTest.test_git_config_hooks_path_idempotent_and_mirrors_blocklist SyncTest.test_hooks_wired_once SyncTest.test_missing_hook_script_blocks_nothing
```

Hook changes (`scripts/git_identity_hook.py`, `scripts/secret_mention_hook.py`, `.githooks/`):

```bash
env -i PATH="$PATH" HOME="$(mktemp -d)" GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null PYTHONDONTWRITEBYTECODE=1 UV_PYTHON_INSTALL_DIR="$(uv python dir)" uv run --offline --no-config --no-project python scripts/test_sync.py GitIdentityHookTest HookTest SyncTest.test_secret_mention_hook
```

Whether a skill may be invoked implicitly: the `manual-only skills` section of `./scripts/check.sh`. It checks one direction of the source flags (a manual-only skill has the Codex setting), not what a client does, and it does not look at this local skill.

```bash
env -i PATH="$PATH" HOME="$(mktemp -d)" GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null PYTHONDONTWRITEBYTECODE=1 UV_PYTHON_INSTALL_DIR="$(uv python dir)" ./scripts/check.sh
```

The full script also runs every test suite, so it needs `ruff`, `shellcheck`, `node` and `uv` or `python3`; `skillevaluator` is used when present. The smoke run needs none of these extras: do not install them for it. The runner image lacks `ruff`, `shellcheck` and `node`: for another author's PR report `check.sh` as NOT TESTED.

## Installed, not proved

| Harness | Installed and read back | Not proved |
| --- | --- | --- |
| Antigravity | skill links in `$HOME/.agents/skills`; plugin name, MCP config, always-on rule pointing at REVIEW.md, a generated skill per command and agent per source agent, each with its name | that the plugin loads or the rule applies |
| Claude Code | a link per skill, command, agent and workflow, and for `AGENTS.md`, `CLAUDE.md`, `REVIEW.md` and `RTK.md`; probe in `.claude.json`; in `settings.json`, the identity hook on `SessionStart` and on `PreToolUse` for Bash and the secret mention hook on `UserPromptSubmit`, each with the exact guarded command for an existing script in the scratch repo; every script a hook command names exists; user keys, servers and hooks kept | that a hook runs or enforces anything |
| Codex | skill links; `AGENTS.md` link; the full-review policy file readable | that Codex follows the invocation policy |
| Pi | skill, `AGENTS.md` and `prompts` links; probe under `mcpServers` | prompt discovery or MCP startup |
| OpenCode | a link per skill and command and the `AGENTS.md` link; probe under `mcp.servers` | that the config is accepted or the command runs |

No harness client is run: a link does not mean a client loaded the skill.

## Not mapped yet

- `./sync.sh --only`, with or without `--dry-run`.
- Generated Antigravity skills and agents beyond their name: description, body, tool mapping.
- Installed files that no source file accounts for.
- Backup and replacement of real files already at a destination (tests only).
- Moving the repo to another path (tests only, Pi).
- Removing or renaming a command, agent or workflow, including stale generated Antigravity files.
- Legacy migrations: Antigravity `skills.json`, Pi's bare-root `mcp.json`, OpenCode's direct `mcp` entries.
- The real `mcp.json` definitions: the run uses a fake server.
- Running the installed hooks, skill scripts, workflow or commands.
