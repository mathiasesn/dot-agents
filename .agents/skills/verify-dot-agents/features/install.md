# Install lifecycle

`./sync.sh` installs this repo into Antigravity, Claude Code, Codex, Pi and OpenCode: it previews, links and writes, stays quiet when nothing changed, follows edited sources and added or removed skills, leaves your own files alone and writes nothing when a config file is malformed.

## Sub-features

- `preview`: before each sync, `--dry-run` lists the links and writes and changes nothing, not even stale links.
- `install`: a fresh sync installs for all five harnesses and keeps user files and keys.
- `repeat`: a second sync changes nothing and prints only headings, warnings and `Done.`.
- `update`: edited commands, agents, instructions and MCP servers replace what was installed.
- `add`: a new skill appears in all five skills directories.
- `prune`: a removed skill's broken links disappear from all five.
- `preflight`: a malformed config stops the sync with exit 1 before any write.

## How to get to it (user POV)

- Run `./sync.sh --dry-run` to preview.
- Run `./sync.sh` to install or update all harnesses.
- `git pull` and run `./sync.sh` again after files were edited, added or removed.

## Driving it with verify.py

Preconditions:

- A clean checkout or export, run from its root. The helper seeds text, Markdown and JavaScript files, a skill directory, a working link and two broken links of your own (one into a folder whose name starts like the repo's) in every directory of yours that the sync writes into (skills, commands, agents, workflows and each harness's config directory), and a `userKey` plus a user MCP server or hook in `$CLAUDE_CONFIG_DIR/.claude.json`, `$CLAUDE_CONFIG_DIR/settings.json`, `$PI_CODING_AGENT_DIR/mcp.json` and `$HOME/.config/opencode/opencode.json`, and a user skill path in `$HOME/.gemini/config/skills.json`. The JSON files have mode 0600, Pi's 0644, and `settings.json` is a link to a file elsewhere, as with a dotfiles repo. All of them must survive every sync. Stale links into the repo in every directory that the sync prunes must go.

The helper runs preview, install, repeat, update, add and prune twice: once with no user files at all (`fresh`) and once with these (`positive`). An ID is `works` only when both passed.

Every ID comes from the same command:

```bash
env -u VIRTUAL_ENV -u CONDA_PREFIX uv run --offline --directory / --no-config --no-project --python '>=3.11' python -I "$PWD/.agents/skills/verify-dot-agents/verify.py"
```

The five skills directories are `$HOME/.agents/skills`, `$CLAUDE_CONFIG_DIR/skills`, `$CODEX_HOME/skills`, `$PI_CODING_AGENT_DIR/skills` and `$HOME/.config/opencode/skills`.

- **Preview (`preview`).** Before every install, repeat, update, add and prune the helper runs `./sync.sh --dry-run` from the repo. Exit 0, no entry changes, and its `[dry-run]` lines, of any kind, equal the `link`, `write` and `unlink stale` lines that the real sync then prints. The real sync is started by its full path from `$HOME`, so both ways to start it are covered.
- **Install (`install`).** `./sync.sh`. Exit 0, five harness headings and `Done.`. Every copied skill is linked as `<skills dir>/<name> -> $REPO/skills/<name>` in all five. The harness files in [README.md](README.md#installed-not-proved) read back. Each config holds exactly your entries plus the managed ones. In the seeded state each rewritten config file keeps its mode and has a backup equal to the original. The stale links are gone. Nothing else is new or changed, including the scratch source, and nothing new is writable by others. `$HOME/.claude`, `$HOME/.claude.json`, `$HOME/.codex` and `$HOME/.pi` do not exist, nothing is named `verify-dot-agents`, the scratch `core.hooksPath` is `.githooks`, whose `commit-msg` and `pre-commit` are executable, and `$REPO/.git/info/blocked-patterns` mirrors the blocklist with mode 0600.
- **Repeat (`repeat`).** `./sync.sh`. No entry differs in type, mode, inode, mtime, link text or content, and the output has only headings, warnings and `Done.`.
- **Update (`update`).** The helper appends a line to every command and agent and to `$REPO/instructions/AGENTS.md`, changes the arguments of the fake server in `$REPO/mcp.json`, adds a line to the blocklist, then runs `./sync.sh`. The generated Antigravity files and the four MCP configs hold the new content, each with a backup equal to the old one, and the blocklist mirror matches again. The rest of the install check holds again and nothing else changes.
- **Add (`add`).** The helper adds `$REPO/skills/zz-verify-probe/SKILL.md`, checks the five links are absent, then runs `./sync.sh`. Exactly five links appear; nothing else changes.
- **Prune (`prune`).** The helper moves that whole skill directory out of the repo, checks the five links are broken, then runs `./sync.sh`. All five are gone by `lstat`, five `unlink stale` lines print and nothing else changes.
- **Preflight (`preflight`).** Once in a home seeded the same way, stale links included (`negative`), and once in an empty one (`bare`), each of the five config files above and `$REPO/mcp.json` in turn holds `{`, then `[]`. Every time both `./sync.sh --dry-run` and `./sync.sh` exit 1, stderr names that file as `invalid JSON` or not a JSON object, no harness heading prints and no entry changes, including `$REPO/.git`.

## Gotchas

- `_prune_links` removes only links into the repo whose target is missing. Deleting just `SKILL.md` leaves the directory, and the links, in place.
- The install backs up the seeded JSON files before rewriting them, so `$HOME/.dot-agents-backup` and one `Backed up` line are expected.
- A new harness file, directory or hook turns `install` red until `check_install` expects it.
- A new config file that the sync reads needs an entry in `USER_JSON`: `preflight` breaks only the files listed there and `$REPO/mcp.json`.
