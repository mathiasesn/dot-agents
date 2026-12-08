# dot-agents

Single Git-backed source of truth for agent skills, commands, subagents, global instructions, and MCP servers across **Antigravity**, **Claude Code**, **Codex**, **Pi**, and **OpenCode**.

## Layout

```mermaid
flowchart TB
    REPO["dot-agents/"]
    REPO --> SKILLS["skills/\nAgent Skills (SKILL.md)"]
    REPO --> CMDS["commands/\nSlash-command workflows"]
    REPO --> AGENTS["agents/\nSubagent definitions"]
    REPO --> INST["instructions/\nAGENTS.md, CLAUDE.md, REVIEW.md, RTK.md"]
    REPO --> WF["workflows/\nClaude Code workflow scripts"]
    REPO --> MCP["mcp.json\nCanonical MCP servers"]
    REPO --> SYNC["sync.sh -> scripts/sync.py\nIdempotent multi-harness wiring"]
```

## How `sync.sh` wires each harness

```mermaid
flowchart LR
    REPO["~/code/dot-agents"]

    REPO -->|"per-item symlinks (live)"| AGY_S["Antigravity Skills\n~/.agents/skills/"]
    REPO -->|"generate plugin (commands, agents, rules, mcp)"| AGY_P["Antigravity Plugin\n~/.gemini/config/plugins/dot-agents/"]
    REPO -->|"per-item symlinks + merge ~/.claude.json"| CC["Claude Code\n~/.claude/"]
    REPO -->|"per-item symlinks (skills, AGENTS.md)"| CX["Codex\n~/.codex/"]
    REPO -->|"symlinks + merge mcp.json"| PI["Pi\n~/.pi/agent/"]
    REPO -->|"per-item symlinks + opencode.json"| OC["OpenCode\n~/.config/opencode/"]
```

## Update flow

```mermaid
flowchart TD
    CHANGE{"What changed?"}
    CHANGE -->|"Edit existing skill or instruction"| LIVE["Live immediately via symlinks\n(Antigravity ~/.agents/skills, Claude Code, Codex, Pi, OpenCode)"]
    CHANGE -->|"Edit existing command or agent"| RESYNC["Re-run ./sync.sh"]
    CHANGE -->|"Edit Antigravity plugin inputs\n(commands, agents, rules, mcp.json)"| RESYNC
    CHANGE -->|"Add or remove a skill, command, agent or workflow"| RESYNC
    RESYNC --> PRUNE["Links new items, regenerates plugin,\nand prunes stale entries"]
```

Commands are installed for Claude, Pi and OpenCode; agents for Claude and the generated
Antigravity plugin. Codex receives skills and `AGENTS.md` only.

## Usage

```bash
# Preview changes
./sync.sh --dry-run

# Apply to all harnesses
./sync.sh

# Apply to a subset
./sync.sh --only antigravity,claude
```

Any replaced non-symlink file or directory is backed up to `~/.dot-agents-backup/<timestamp>/`
(paths outside `~` under `_abs/`). A replaced symlink is logged with its old target.

## Bootstrapping a remote machine

```bash
git clone <your-repo-url> ~/code/dot-agents
git -C ~/code/dot-agents config core.hooksPath .githooks
~/code/dot-agents/sync.sh
```

`sync.sh` also sets `core.hooksPath` (when not already `.githooks`) and mirrors `~/.config/dot-agents/blocked-patterns` into `.git/info/blocked-patterns` (except with `--dry-run`), so the secret guard and skill checks stay active even inside sandboxed commits.
The hooks check generic secret shapes plus internal names (hosts, repos, companies) from
the untracked `~/.config/dot-agents/blocked-patterns` (or `$DOT_AGENTS_BLOCKLIST`, falling back to `.git/info/blocked-patterns`). Commits fail closed if no blocklist is readable unless `DOT_AGENTS_ALLOW_NO_BLOCKLIST=1` is set on a fresh machine.
`pre-commit` runs unit tests, `ruff`, `shellcheck`, and offline `skillevaluator tier1` checks (`schema,version,pii,license,unicode,quality,lint,dependency`) on staged skills when `skillevaluator` is on `PATH` (`uv tool install --python 3.13 "skillevaluator[all]"`). Run `./scripts/check.sh` to execute the full suite locally.
It honors `CLAUDE_CONFIG_DIR`, `CODEX_HOME` and `PI_CODING_AGENT_DIR` when they are set.

It installs skills, commands, agents, Claude Code workflows, instructions and MCP servers. It does not create the
user-specific files some skills read: `~/.claude/TASK-CONTEXT.md`,
`~/.claude/hooks/pr_post_guard.py`, `~/.claude/hooks/block-destructive-git.py`,
`~/.claude/hooks/pr_code_container.py` (blocks another author's PR code on the host),
`~/.claude/evals/stage.sh`, and the
`claude-sync` skill. Create them before using plan-task, orchestrate, full-review,
ship-spec, address-review or learn-from-prs; those skills stop and name a missing file.
These hooks are Claude Code only: Codex, Pi, OpenCode and Antigravity get none of these guards,
so the review skills' isolation rules are prose there.
Scripts run from their skill directory; a few older examples spell out
`~/.claude/skills/...`, which only exists in a Claude Code install.
