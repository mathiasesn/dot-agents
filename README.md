<div align="center">

<img src="assets/hero.svg" alt="dot-agents: one Git repo wired into Antigravity, Claude Code, Codex, Pi and OpenCode" width="100%">

<h1>dot-agents</h1>

**Teach one agent something. All five know it.**

[![check](https://github.com/mathiasesn/dot-agents/actions/workflows/check.yml/badge.svg)](https://github.com/mathiasesn/dot-agents/actions/workflows/check.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

[Quick start](#-quick-start) · [The loop](#-the-loop) · [What's inside](#-whats-inside) · [How sync works](#-how-sync-works) · [Safety nets](#%EF%B8%8F-safety-nets) · [Before you use it](#-before-you-use-it)

</div>

Every coding agent wants its skills, instructions and MCP servers in a different folder and a
different format. Copy them around by hand and they drift apart within a week.

dot-agents keeps one copy in Git and links it into **Antigravity**, **Claude Code**, **Codex**,
**Pi** and **OpenCode**. Edit a skill once, and every harness has it, with history, review and CI.

---

## ⚡ Quick start

```bash
git clone https://github.com/mathiasesn/dot-agents.git ~/code/dot-agents
cd ~/code/dot-agents
./sync.sh --dry-run   # preview, write nothing
./sync.sh             # wire every harness
```

```text
[claude]
  link ~/.claude/skills/diagnose -> ~/code/dot-agents/skills/diagnose
  link ~/.claude/commands/ship-spec.md -> ~/code/dot-agents/commands/ship-spec.md
  ...
Done.
```

Only use some of them? `./sync.sh --only claude,codex`

> [!IMPORTANT]
> These are my working instructions, and sync installs them as your global `AGENTS.md`.
> Fork the repo and edit `instructions/` to make them yours. Files that sync replaces are
> [backed up first](#nothing-gets-lost).

---

## 🔁 The loop

The skills are built to hand work to each other, from a vague idea to a merged PR, and then to
learn from the review.

```mermaid
flowchart LR
    IDEA(["💡 Idea"]) --> PLAN["/plan-task<br/>interview → spec.md"]
    PLAN --> SHIP["/ship-spec<br/>build, review, fix"]
    SHIP --> PR["Draft PR"]
    PR --> ADDR["/address-review<br/>fix or push back"]
    ADDR --> MERGED(["🚀 Merged"])
    MERGED --> LEARN["/learn-from-prs<br/>lessons → skills"]
    LEARN -.->|"next idea starts smarter"| PLAN
```

Three ideas run through all of it:

- **Proof over opinion.** `/full-review` tries to prove each finding with a failing run, and `/diagnose` won't fix a bug it hasn't seen fail.
- **You hold the button.** `/ship-spec` never pushes or opens a PR without a yes, and never merges.
- **Never the same mistake twice.** `/correct` turns a repeated mistake into a type, a lint or a test, not another line in a prompt.

---

## 📦 What's inside

### 🛠️ Skills

**Plan and design**

| Skill | What it does |
|---|---|
| `plan-task` | Interviews you into a complete `spec.md` before any code |
| `architect` | Sketches types, signatures and module structure before code, then stays in the loop |
| `principle-redesign-from-first-principles` | Applies when integrating a new requirement into an existing design |
| `why` | Cited answers on design rationale, tradeoffs, regressions and postmortems |
| `show-me` | Draws the current topic as diagrams, code sketches or an HTML page |

**Fix and verify**

| Skill | What it does |
|---|---|
| `diagnose` | See a bug fail, find every cause, fix each at its root, add a regression test |
| `principle-fix-root-causes` | Traces each symptom to the first place things went wrong and fixes it there |
| `create-verification-skill` | Generates a project-local skill that launches the app, drives it like a user and captures proof |
| `no-comments` | Strips comments with the `comment-sicko` agent, then fixes the workarounds they excused |

**Review and PRs**

| Skill | What it does |
|---|---|
| `full-review` | Up to six parallel reviewers, picked by the diff, among them a live tester and Codex as a second model; proves each finding with a failing run |
| `triage-findings` | Walks you through review findings one at a time, fixing or drafting replies |
| `review-pr` | Reviews someone else's PR, reproducing every finding at the PR head |
| `address-review` | Handles a new reviewer round on your own PR: fix or push back with proof, reply as one review |
| `prs` | Lists your open PRs and what each needs next, or the PRs waiting on your review |

**Learn and improve**

| Skill | What it does |
|---|---|
| `correct` | Makes a repeated agent mistake impossible with architecture, types, a lint or a test |
| `learn-from-prs` | Mines your recent PRs for review lessons and folds them into the PR skills |
| `retro` | Runs a retrospective on a coding session |
| `skillevaluator` | Runs and interprets SkillEvaluator benchmarks for skills |
| `handoff` | Compacts the conversation into a handoff doc for the next agent |

### ⌨️ Commands

| Command | What it does |
|---|---|
| `/ship-spec` | Builds a change and review-fixes it until no blocking findings remain, then drafts the PR |
| `/orchestrate` | Splits a task into subtasks for `implementer` agents, then verifies, reviews and simplifies |
| `/review-loop` | Reviews every open PR that requests your review and carries the `human-review` label |
| `/address-loop` | Works through your PRs that need attention, oldest first, each in its own background session |
| `/pr-steward` | One scheduled pass over assigned PRs: triage, dispatch reviews, report blockers |

<details>
<summary><b>🤖 Subagents</b>: the workers behind the skills and commands</summary>

| Agent | What it does |
|---|---|
| `implementer` | Implements one scoped subtask delegated by the orchestrator |
| `reviewer` | Reviews or live-tests a change for `/orchestrate` |
| `comment-sicko` | A deranged comment-hater that savors deletion and condemns workaround code |
| `review-worker` | Slim agent for `/full-review`: context review and proving findings, without the skill listing |
| `review-clerk` | Cheapest agent for `/full-review`: merges findings and re-runs proofs, without edit tools or `CLAUDE.md` |
| `pr-miner` | Read-only subagent that mines dumped PR text for review lessons without shell or write tools |

</details>

<details>
<summary><b>🗂️ Repo layout</b></summary>

```text
dot-agents/
├── skills/         Agent Skills (SKILL.md), shared by every harness
├── commands/       Slash-command workflows
├── agents/         Subagent definitions
├── instructions/   AGENTS.md, CLAUDE.md, REVIEW.md, RTK.md
├── workflows/      Claude Code workflow scripts
├── mcp.json        Canonical MCP servers (huggingface, playwright)
├── assets/         README artwork
├── sync.sh         → scripts/sync.py, the idempotent multi-harness wiring
├── scripts/        sync, tests, checks, Claude Code hooks
└── .githooks/      secret guard, lint and skill checks
```

</details>

---

## 🔌 How sync works

Symlinks wherever the harness follows them, generated or merged config where it doesn't.

|                  | Lives in | Skills | Commands | Subagents | Workflows | Instructions | MCP |
|------------------|----------|:------:|:--------:|:---------:|:---------:|:------------:|:---:|
| **Antigravity**  | `~/.agents/skills/`, `~/.gemini/config/plugins/dot-agents/` | ✅ | ✅ ¹ | ✅ ¹ | — | `AGENTS.md` ¹ | ✅ |
| **Claude Code**  | `~/.claude/`, `~/.claude.json` | ✅ | ✅ | ✅ | ✅ | all four | ✅ |
| **Codex**        | `~/.codex/` | ✅ | — | — | — | `AGENTS.md` | — |
| **Pi**           | `~/.pi/agent/` | ✅ | ✅ | — | — | `AGENTS.md` ² | ✅ |
| **OpenCode**     | `~/.config/opencode/` | ✅ | ✅ | — | — | `AGENTS.md` | ✅ |

¹ Generated as a plugin, not linked. ² Pi keeps an `AGENTS.md` or `prompts` it already has; sync logs a skip.

`CLAUDE_CONFIG_DIR`, `CODEX_HOME` and `PI_CODING_AGENT_DIR` are honored when set.

### Do I need to re-run it?

| You changed | Re-run `./sync.sh`? |
|---|---|
| The text of a skill | **No**, it's live everywhere |
| The text of a command, subagent or instruction file | **Only for Antigravity**, live elsewhere |
| `mcp.json` | **Yes** |
| Added or removed a skill, command, subagent or workflow | **Yes**, it links the new and prunes the stale |

Not sure? Run it. Sync is idempotent. It only adds and updates MCP servers, so delete a removed
one from each harness's own config.

### Nothing gets lost

Any real file or directory that sync replaces goes to `~/.dot-agents-backup/<timestamp>/` first
(paths outside `~` go under `_abs/`). A replaced symlink is logged with its old target.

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
