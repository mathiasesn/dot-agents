<div align="center">

# 🧠 dot-agents

**One Git repo. Every coding agent. Same brain.**

Skills, commands, subagents, global instructions and MCP servers, kept in one place
and wired into **Antigravity**, **Claude Code**, **Codex**, **Pi** and **OpenCode** with a single command.

[![check](https://github.com/mathiasesn/dot-agents/actions/workflows/check.yml/badge.svg)](https://github.com/mathiasesn/dot-agents/actions/workflows/check.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

[Quick start](#-quick-start) · [What's inside](#-whats-inside) · [How sync works](#-how-sync-works) · [Safety nets](#-safety-nets) · [Before you use it](#-before-you-use-it)

</div>

---

## ⚡ Quick start

```bash
git clone https://github.com/mathiasesn/dot-agents.git ~/code/dot-agents
git -C ~/code/dot-agents config core.hooksPath .githooks
~/code/dot-agents/sync.sh
```

That's it. Edit a skill in the repo and every harness sees the change immediately.

```bash
./sync.sh --dry-run                  # preview, write nothing
./sync.sh                            # wire every harness
./sync.sh --only antigravity,claude  # just a subset
```

> [!TIP]
> `sync.sh` is idempotent: run it as often as you like. It honors `CLAUDE_CONFIG_DIR`,
> `CODEX_HOME` and `PI_CODING_AGENT_DIR` when they are set.

---

## 📦 What's inside

```text
dot-agents/
├── skills/         Agent Skills (SKILL.md), shared by every harness
├── commands/       Slash-command workflows
├── agents/         Subagent definitions
├── instructions/   AGENTS.md, CLAUDE.md, REVIEW.md, RTK.md
├── workflows/      Claude Code workflow scripts
├── mcp.json        Canonical MCP servers (huggingface, playwright)
├── sync.sh         → scripts/sync.py, the idempotent multi-harness wiring
├── scripts/        sync, tests, checks, Claude Code hooks
└── .githooks/      secret guard, lint and skill checks
```

<details>
<summary><b>🛠️ Skills</b> (19)</summary>

| Skill | What it does |
|---|---|
| `address-review` | Handles a new reviewer round on your own PR: fix or push back with proof, reply as one review |
| `architect` | Sketches types, signatures and module structure before code, then stays in the loop |
| `correct` | Makes a repeated agent mistake impossible with architecture, types, a lint or a test |
| `create-verification-skill` | Generates a project-local skill that launches the app, drives it like a user and captures proof |
| `diagnose` | See a bug fail, find every cause, fix each at its root, add a regression test |
| `full-review` | Up to six parallel reviewers, picked by the diff, among them a live tester and Codex as a second model; proves each finding with a failing run |
| `handoff` | Compacts the conversation into a handoff doc for the next agent |
| `learn-from-prs` | Mines your recent PRs for review lessons and folds them into the PR skills |
| `no-comments` | Strips comments with the `comment-sicko` agent, then fixes the workarounds they excused |
| `plan-task` | Interviews you into a complete `spec.md` before any code |
| `principle-fix-root-causes` | Traces each symptom to the first place things went wrong and fixes it there |
| `principle-redesign-from-first-principles` | Applies when integrating a new requirement into an existing design |
| `prs` | Lists your open PRs and what each needs next, or the PRs waiting on your review |
| `retro` | Runs a retrospective on a coding session |
| `review-pr` | Reviews someone else's PR, reproducing every finding at the PR head |
| `show-me` | Draws the current topic as diagrams, code sketches or an HTML page |
| `skillevaluator` | Runs and interprets SkillEvaluator benchmarks for skills |
| `triage-findings` | Walks you through review findings one at a time, fixing or drafting replies |
| `why` | Cited answers on design rationale, tradeoffs, regressions and postmortems |

</details>

<details>
<summary><b>⌨️ Commands</b> (5)</summary>

| Command | What it does |
|---|---|
| `/address-loop` | Works through your PRs that need attention, oldest first, each in its own background session |
| `/orchestrate` | Splits a task into subtasks for `implementer` agents, then verifies, reviews and simplifies |
| `/pr-steward` | One scheduled pass over assigned PRs: triage, dispatch reviews, report blockers |
| `/review-loop` | Reviews every open PR that requests your review and carries the `human-review` label |
| `/ship-spec` | Builds a change and review-fixes it until no blocking findings remain, then drafts the PR |

</details>

<details>
<summary><b>🤖 Subagents</b> (6)</summary>

| Agent | What it does |
|---|---|
| `implementer` | Implements one scoped subtask delegated by the orchestrator |
| `reviewer` | Reviews or live-tests a change for `/orchestrate` |
| `comment-sicko` | A deranged comment-hater that savors deletion and condemns workaround code |
| `review-worker` | Slim agent for `/full-review`: context review and proving findings, without the skill listing |
| `review-clerk` | Cheapest agent for `/full-review`: merges findings and re-runs proofs, without edit tools or `CLAUDE.md` |
| `pr-miner` | Read-only subagent that mines dumped PR text for review lessons without shell or write tools |

</details>

---

## 🔌 How sync works

```mermaid
flowchart LR
    REPO[("~/code/dot-agents")]

    REPO -->|"per-item symlinks (live)"| AGY_S["Antigravity skills<br/>~/.agents/skills/"]
    REPO -->|"generated plugin"| AGY_P["Antigravity plugin<br/>~/.gemini/config/plugins/dot-agents/"]
    REPO -->|"symlinks + merge ~/.claude.json"| CC["Claude Code<br/>~/.claude/"]
    REPO -->|"symlinks"| CX["Codex<br/>~/.codex/"]
    REPO -->|"symlinks + merge mcp.json"| PI["Pi<br/>~/.pi/agent/"]
    REPO -->|"symlinks + opencode.json"| OC["OpenCode<br/>~/.config/opencode/"]
```

### What each harness gets

|                  | Skills | Commands | Subagents | Workflows | Instructions | MCP servers |
|------------------|:------:|:--------:|:---------:|:---------:|:------------:|:-----------:|
| **Antigravity**  | ✅ | ✅ ¹ | ✅ ¹ | — | `AGENTS.md` ¹ | ✅ ¹ |
| **Claude Code**  | ✅ | ✅ | ✅ | ✅ | ✅ all four | ✅ |
| **Codex**        | ✅ | — | — | — | `AGENTS.md` | — |
| **Pi**           | ✅ | ✅ | — | — | `AGENTS.md` | ✅ |
| **OpenCode**     | ✅ | ✅ | — | — | `AGENTS.md` | ✅ |

¹ Through the generated plugin, so changes need a re-run of `./sync.sh`.

### When to re-run `sync.sh`

```mermaid
flowchart TD
    CHANGE{"What changed?"}
    CHANGE -->|"Edited a skill or instruction"| LIVE["✨ Live immediately via symlinks"]
    CHANGE -->|"Edited a command or agent"| RESYNC["🔁 Re-run ./sync.sh"]
    CHANGE -->|"Edited Antigravity plugin inputs<br/>(commands, agents, rules, mcp.json)"| RESYNC
    CHANGE -->|"Added or removed a skill,<br/>command, agent or workflow"| RESYNC
    RESYNC --> PRUNE["Links new items, regenerates the plugin<br/>and prunes stale entries"]
```

> [!NOTE]
> Nothing is lost. Any non-symlink file or directory that sync replaces is backed up to
> `~/.dot-agents-backup/<timestamp>/` (paths outside `~` go under `_abs/`).
> A replaced symlink is logged with its old target.

---

## 🛡️ Safety nets

| Guard | What it does |
|---|---|
| **Secret guard** (`pre-commit`, `commit-msg`) | Blocks generic secret shapes plus internal names (hosts, repos, companies) in staged files and commit messages |
| **Checks** (`pre-commit`) | Unit tests, `ruff`, `shellcheck`, and offline `skillevaluator tier1` checks on staged skills |
| **Git identity hook** (Claude Code) | Drops placeholder repo-level identities on session start, blocks setting a repo-level `user.name`/`user.email`, and blocks `git push` (also via `cd`/`-C`) when an unpushed commit has another author's email |
| **Secret mention hook** (Claude Code) | Blocks a prompt that `@`-attaches a secrets file (shell rc files, `.env*`/`.envrc`, `.netrc`, `.npmrc`, cloud and kube configs, `*.pem`, private SSH keys; symlinks resolved), which would paste every secret in it into the transcript. Templates like `.env.example` pass |
| **CI** | Runs `./scripts/check.sh` on every push to `main` and every PR |

Run the full suite locally with `./scripts/check.sh`.

<details>
<summary><b>How the blocklist works</b></summary>

- Internal names come from the untracked `~/.config/dot-agents/blocked-patterns`
  (or `$DOT_AGENTS_BLOCKLIST`, falling back to `.git/info/blocked-patterns`).
- `sync.sh` sets `core.hooksPath` (when not already `.githooks`) and mirrors the blocklist
  into `.git/info/blocked-patterns` (except with `--dry-run`), so the guards stay active even
  inside sandboxed commits.
- Commits **fail closed** when no blocklist is readable. On a fresh machine, set
  `DOT_AGENTS_ALLOW_NO_BLOCKLIST=1` to bypass.
- The `skillevaluator` checks (`schema,version,pii,license,unicode,quality,lint,dependency`)
  run when `skillevaluator` is on `PATH`:

  ```bash
  uv tool install --python 3.13 "skillevaluator[all]"
  ```

</details>

---

## 🧩 Before you use it

`sync.sh` installs skills, commands, agents, Claude Code workflows, instructions and MCP servers.
It does **not** create the user-specific files some skills read:

- `~/.claude/TASK-CONTEXT.md`
- `~/.claude/hooks/pr_post_guard.py`
- `~/.claude/hooks/block-destructive-git.py`
- `~/.claude/hooks/pr_code_container.py` (blocks another author's PR code on the host)
- `~/.claude/evals/stage.sh`
- the `claude-sync` skill

Create them before using `plan-task`, `orchestrate`, `full-review`, `ship-spec`,
`address-review` or `learn-from-prs`. Those skills stop and name a missing file.

> [!WARNING]
> These hooks are Claude Code only. Codex, Pi, OpenCode and Antigravity get none of these guards,
> so the review skills' isolation rules are prose there.

Scripts run from their skill directory. A few older examples spell out `~/.claude/skills/...`,
which only exists in a Claude Code install.

---

<div align="center">

[MIT](LICENSE) © 2026 Mathias Nielsen

</div>
