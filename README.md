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
    REPO --> MCP["mcp.json\nCanonical MCP servers"]
    REPO --> SYNC["sync.sh -> scripts/sync.py\nIdempotent multi-harness wiring"]
```

## How `sync.sh` wires each harness

```mermaid
flowchart LR
    REPO["~/code/dot-agents"]

    REPO -->|"skills.json pointer (live)"| AGY_S["Antigravity Skills\n~/.gemini/config/skills.json"]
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
    CHANGE -->|"Edit existing skill, instruction, command, or agent"| LIVE["Live immediately via symlinks\n(Claude Code, Codex, Pi, OpenCode)\nand skills.json (Antigravity skills)"]
    CHANGE -->|"Edit Antigravity plugin inputs\n(commands, agents, rules, mcp.json)"| RESYNC["Re-run ./sync.sh"]
    CHANGE -->|"Add or remove a skill, command, or agent"| RESYNC
    RESYNC --> PRUNE["Links new items, regenerates plugin,\nand prunes stale Antigravity entries"]
```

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
