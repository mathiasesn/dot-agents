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

- [Install lifecycle](./install.md): preview, install, repeat, update, add, prune and preflight failure.

## Which check for which change

Run these from the repo root, in addition to the helper. Each runs in an empty environment with a temporary HOME, so no blocklist or config override of yours is inherited. They execute repo code on the host: for another author's PR, run them in the runner from [SKILL.md](../SKILL.md#another-authors-pr) or not at all.

Any change to `sync.py` or `sync.sh`:

```bash
env -i PATH="$PATH" HOME="$(mktemp -d)" TMPDIR="${TMPDIR:-/tmp}" GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null PYTHONDONTWRITEBYTECODE=1 UV_PYTHON_INSTALL_DIR="$(uv --no-config python dir)" uv run --offline --directory / --no-config --no-project python "$PWD/scripts/test_sync.py" SyncTest
```

What it adds to the helper's run (to run one alone, put `SyncTest.` before its name):

- Backups and linked parents: `test_backups_outside_home_do_not_collide`, `test_relative_config_backups_survive_multiple_runs`, `test_symlinked_parents_preserve_sources`.
- Moving the repo and keeping what you own, for Pi only: `test_pi_repairs_links_after_repo_moves`, `test_pi_preserves_custom_paths`.
- Preflight and wiring: `test_bad_json_aborts_before_any_write`, `test_git_config_failure_aborts_before_harness_writes`, `test_git_config_hooks_path_idempotent_and_mirrors_blocklist`, `test_hooks_wired_once`, `test_missing_hook_script_blocks_nothing`, `test_preserve_git_hooks`.

Hook changes (`scripts/git_identity_hook.py`, `scripts/address_review_post_hook.py`, `scripts/ui_screenshot_hook.py`, `scripts/secret_mention_hook.py`, `.githooks/`), and changes to `skills/address-review/scripts/` or `skills/review-pr/scripts/`, whose code the address-review hook uses:

```bash
env -i PATH="$PATH" HOME="$(mktemp -d)" TMPDIR="${TMPDIR:-/tmp}" GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null PYTHONDONTWRITEBYTECODE=1 UV_PYTHON_INSTALL_DIR="$(uv --no-config python dir)" uv run --offline --directory / --no-config --no-project python "$PWD/scripts/test_sync.py" GitIdentityHookTest AddressReviewPostHookTest UiScreenshotHookTest HookTest SyncTest.test_secret_mention_hook SyncTest.test_git_config_hooks_path_idempotent_and_mirrors_blocklist
```

Whether a skill may be invoked implicitly: the `manual-only skills` section of `./scripts/check.sh`. It checks that the source flags agree (a skill is manual-only in both Claude Code and Codex, or in neither), not what a client does, and it does not look at this local skill.

```bash
env -i PATH="$PATH" HOME="$(mktemp -d)" TMPDIR="${TMPDIR:-/tmp}" GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null PYTHONDONTWRITEBYTECODE=1 UV_PYTHON_INSTALL_DIR="$(uv --no-config python dir)" ./scripts/check.sh
```

The full script also runs every test suite, so it needs `ruff`, `shellcheck`, `node` and `uv` or `python3`; `skillevaluator` is used when present. The smoke run needs none of these extras: do not install them for it. The runner image lacks `ruff`, `shellcheck` and `node`: for another author's PR report `check.sh` as NOT TESTED, and the lint checks of `pre-commit` too, because `HookTest.test_pre_commit_ruff_and_shellcheck` passes there without checking anything.

## Installed, not proved

| Harness | Installed and read back | Not proved |
| --- | --- | --- |
| Antigravity | skill links in `$HOME/.agents/skills`; plugin name, MCP config, always-on rule with the text of `AGENTS.md` and a pointer to REVIEW.md, a generated skill per command and agent per source agent, each with closed frontmatter, its name and source text, and the agents marked as subagents | that the plugin loads or the rule applies |
| Claude Code | a link per skill, command, agent and workflow, and for `AGENTS.md`, `CLAUDE.md`, `REVIEW.md` and `RTK.md`; probe in `.claude.json`; in `settings.json`, the identity hook on `SessionStart` and on `PreToolUse` for Bash, the address-review post hook on `PreToolUse` for Bash and the secret mention hook on `UserPromptSubmit`, each as exactly one `command` hook with the guarded command for an existing script in the scratch repo; user keys, servers and hooks unchanged | that a hook runs or enforces anything |
| Codex | skill links; `AGENTS.md` link; the full-review policy file readable | that Codex follows the invocation policy |
| Pi | skill, `AGENTS.md` and `prompts` links; probe under `mcpServers` | prompt discovery or MCP startup |
| OpenCode | a link per skill and command and the `AGENTS.md` link; probe under `mcp.servers` | that the config is accepted or the command runs |

In both states (empty and seeded home) nothing else is new or changed: every other new file, link or directory fails the run, and so does any change to your files, your links, file modes or the scratch source.

No harness client is run: a link does not mean a client loaded the skill.

## Not mapped yet

- The default config paths, used when `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `PI_CODING_AGENT_DIR` or `DOT_AGENTS_BLOCKLIST` is unset: the helper always sets all four (`SyncTest` covers the defaults).
- `./sync.sh --only`, with or without `--dry-run`.
- `./sync.sh --doctor`, and the refusal when a managed directory is a file, a broken link or part of another checkout, when a generated Antigravity folder or file leads into this one or a folder of live links, cannot be read or holds another checkout, when a file it writes is not a regular file, or when a folder it needs is locked or read-only (tests only: `test_doctor_*`, `test_file_where_a_directory_belongs`, `test_blocked_*`, `test_antigravity_plugin_*`, `test_unwritable_*`, `test_locked_and_read_only_folders`, `test_read_only_folder_*`, `test_every_permission_problem_is_named`, `test_unusable_backup_folder`, `test_backup_to_another_disk`).
- Running `./sync.sh` from a linked Git worktree, where the blocklist mirror goes into the shared Git directory: the scratch repo is a plain one.
- The description and tool mapping of generated Antigravity skills and agents, and the other fields of `plugin.json`.
- Backup and replacement of real files already at a destination (tests only).
- Adding a command, agent or workflow to an existing install: the `add` step adds only a skill.
- Replacing a link at a destination that points somewhere else (tests only: `test_relink_logs_old_target`).
- Replacing the older unguarded hook entry (tests only: `test_missing_hook_script_blocks_nothing`).
- Moving the repo to another path (tests only, Pi).
- Stale generated Antigravity files, after a command or agent was removed or renamed.
- Unusual homes and sources (some in `SyncTest`): unreadable directories, linked parent directories, a Pi `AGENTS.md` or `prompts` of your own, an agent with an invalid name, no blocklist, a failing `git config`.
- The wording of what `./sync.sh` prints: the warnings, the skip and `Backed up` lines and the error for a failing `git config`.
- Legacy migrations: Antigravity `skills.json`, Pi's bare-root `mcp.json`, OpenCode's direct `mcp` entries.
- How the real `mcp.json` servers are converted, and what a client accepts in them: the run rejects any top-level key but `mcpServers`, checks the types of the known server fields, lets unknown server fields pass and installs a fake server.
- Running the installed hooks, skill scripts, workflow or commands.
