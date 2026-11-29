# dot-agents

Single Git-backed source of truth for agent skills, commands, subagents, global instructions, and MCP servers across **Antigravity**, **Claude Code**, **Codex**, **Pi**, and **OpenCode**.

## Layout

- `skills/` — Shared Agent Skills (`<name>/SKILL.md`, live-linked across all harnesses).
- `commands/` — Reusable slash-command prompts (linked for Claude/Pi/OpenCode; generated as skills in Antigravity).
- `agents/` — Subagent definitions (linked for Claude; translated to Antigravity frontmatter/tool names).
- `instructions/` — `AGENTS.md` (harness-neutral), `CLAUDE.md`, `REVIEW.md`, `RTK.md`.
- `mcp.json` — Canonical MCP servers (no hardcoded secrets).
- `sync.sh` — Idempotent sync script (`scripts/sync.py`).

## Usage

```bash
# Preview changes
./sync.sh --dry-run

# Apply to all harnesses
./sync.sh

# Apply to a subset
./sync.sh --only antigravity,claude
```

Any replaced non-symlink file or directory is backed up to `~/.dot-agents-backup/<timestamp>/`.

## Bootstrapping a remote machine

```bash
git clone <your-repo-url> ~/code/dot-agents
~/code/dot-agents/sync.sh
```
