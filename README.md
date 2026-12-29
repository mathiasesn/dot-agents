<div align="center">

<img src="assets/hero.svg" alt="dot-agents: one Git repo wired into Antigravity, Claude Code, Codex, Pi and OpenCode" width="100%">

<h1>🧠 dot-agents</h1>

**Teach one agent something. All five know it.**

[![check](https://github.com/mathiasesn/dot-agents/actions/workflows/check.yml/badge.svg)](https://github.com/mathiasesn/dot-agents/actions/workflows/check.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

[Quick start](#-quick-start) · [The loop](#-the-loop) · [Proof, not vibes](#-proof-not-vibes) · [What's inside](#-whats-inside) · [How sync works](#-how-sync-works) · [Safety nets](#%EF%B8%8F-safety-nets) · [Before you use it](#-before-you-use-it)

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

<img src="assets/sync.svg" alt="Terminal: the first sync.sh run links skills and commands into Claude Code and Codex, the second finds nothing to change" width="100%">

Only use some of them? `./sync.sh --only claude,codex`

> [!IMPORTANT]
> These are my working instructions, and sync installs them as your global `AGENTS.md`.
> Fork the repo and edit `instructions/` to make them yours. Files that sync replaces are
> [backed up first](#nothing-gets-lost).

---

## 🔁 The loop

The skills are built to hand work to each other, from a vague idea to a merged PR, and then to
learn from the review.

<img src="assets/loop.svg" alt="The loop: an idea goes to /plan-task, /ship-spec, a draft PR, /address-review and merge, then /learn-from-prs feeds the lessons back into the next /plan-task" width="100%">

Three ideas run through all of it:

- **Proof over opinion.** `/full-review` tries to prove each finding with a failing run, and `/diagnose` won't fix a bug it hasn't seen fail.
- **You hold the button.** `/ship-spec` opens draft PRs only, and nothing gets posted to a reviewer, marked ready or merged without you.
- **Never the same mistake twice.** `/correct` turns a repeated mistake into a type, a lint or a test, not another line in a prompt.

---

## 🔬 Proof, not vibes

AI reviewers love a confident guess. `/full-review` sends up to six reviewers at your diff in
parallel, then a verifier goes after what they found.

<img src="assets/full-review.svg" alt="A diff goes to up to six parallel reviewers: context, code-review, security, ocr, live and codex. Findings are merged and verified, refuted ones are dropped, and the rest go into one ranked report" width="100%">

A proven finding comes with a `run.sh` that fails, ready to become a regression test. One that
can't be reproduced is listed as unverified, never dressed up as fact. The review only reports:
[`/triage-findings`](skills/triage-findings/SKILL.md) then walks you through the fixes.

---

## 📦 What's inside

| When you think... | Run |
|---|---|
| "I have a rough idea" | [`/plan-task`](skills/plan-task/SKILL.md) |
| "Just build it, properly" | [`/ship-spec`](commands/ship-spec.md) |
| "It's broken and I don't know why" | [`/diagnose`](skills/diagnose/SKILL.md) |
| "Would this survive a real review?" | [`/full-review`](skills/full-review/SKILL.md) |
| "They left 14 comments on my PR" | [`/address-review`](skills/address-review/SKILL.md) |
| "Which PR needs me next?" | [`/prs`](skills/prs/SKILL.md) |
| "Who built it like this, and why?" | [`/why`](skills/why/SKILL.md) |
| "The agent did it AGAIN" | [`/correct`](skills/correct/SKILL.md) |

<details>
<summary><b>🛠️ All skills</b></summary>

**Plan and design**

| Skill | What it does |
|---|---|
| [`plan-task`](skills/plan-task/SKILL.md) | Interviews you into a complete `spec.md` before any code |
| [`architect`](skills/architect/SKILL.md) | Sketches types, signatures and module structure before code, then stays in the loop |
| [`principle-redesign-from-first-principles`](skills/principle-redesign-from-first-principles/SKILL.md) | Applies when integrating a new requirement into an existing design |
| [`how`](skills/how/SKILL.md) | Explains how a part of the codebase works, from a read-only pass over the code (adapted from [pstack](https://github.com/cursor/plugins/tree/main/pstack), MIT) |
| [`why`](skills/why/SKILL.md) | Cited answers on design rationale, tradeoffs, regressions and postmortems (from [pstack](https://github.com/cursor/plugins/tree/main/pstack), MIT) |
| [`show-me`](skills/show-me/SKILL.md) | Draws the current topic as diagrams, code sketches or an HTML page |
| [`teach`](skills/teach/SKILL.md) | Runs `how` and `why` and blends them into one plain explanation, diagram by diagram (adapted from [pstack](https://github.com/cursor/plugins/tree/main/pstack), MIT) |

**Build, fix and verify**

| Skill | What it does |
|---|---|
| [`orchestrate`](skills/orchestrate/SKILL.md) | Splits a task into subtasks for `implementer` agents, then verifies, reviews and simplifies |
| [`diagnose`](skills/diagnose/SKILL.md) | See a bug fail, find every cause, fix each at its root, add a regression test |
| [`create-formal-verification-skill`](skills/create-formal-verification-skill/SKILL.md) | Generates a project-local skill that checks one property tests rarely reach, such as a race, with a model checker, verifier, proof or property tests (adapted from [pstack](https://github.com/cursor/plugins/tree/main/pstack), MIT) |
| [`principle-fix-root-causes`](skills/principle-fix-root-causes/SKILL.md) | Traces each symptom to the first place things went wrong and fixes it there |
| [`hillclimb`](skills/hillclimb/SKILL.md) | Improves one number over many attempts, keeping only changes that beat the noise (adapted from [pstack](https://github.com/cursor/plugins/tree/main/pstack), MIT) |
| [`create-verification-skill`](skills/create-verification-skill/SKILL.md) | Generates a project-local skill that launches the app, drives it like a user and captures proof (adapted from [pstack](https://github.com/cursor/plugins/tree/main/pstack), MIT) |
| [`maintain-verification-skill`](skills/maintain-verification-skill/SKILL.md) | Audits a repo's `verify-*` skill against the current app, drives every feature and drafts proven corrections (adapted from [pstack](https://github.com/cursor/plugins/tree/main/pstack), MIT) |
| [`maintain-formal-verification-skill`](skills/maintain-formal-verification-skill/SKILL.md) | Brings a formal check back in line with changed code, and tells drift from a real bug (adapted from [pstack](https://github.com/cursor/plugins/tree/main/pstack), MIT) |
| [`no-comments`](skills/no-comments/SKILL.md) | Strips comments with the `comment-sicko` agent, then fixes the workarounds they excused |

**Review and PRs**

| Skill | What it does |
|---|---|
| [`full-review`](skills/full-review/SKILL.md) | Up to six parallel reviewers, picked by the diff, among them a live tester and Codex as a second model; proves each finding with a failing run |
| [`blast-radius`](skills/blast-radius/SKILL.md) | Finds what a change could break outside its diff, and proves the one fact that makes it safe (adapted from [pstack](https://github.com/cursor/plugins/tree/main/pstack), MIT) |
| [`triage-findings`](skills/triage-findings/SKILL.md) | Walks you through review findings one at a time, fixing or drafting replies |
| [`benchmark-checklist`](skills/benchmark-checklist/SKILL.md) | Vets a performance number with seven questions before you report or act on it (adapted from [pstack](https://github.com/cursor/plugins/tree/main/pstack), MIT) |
| [`review-pr`](skills/review-pr/SKILL.md) | Reviews someone else's PR, reproducing every finding at the PR head |
| [`address-review`](skills/address-review/SKILL.md) | Handles a new reviewer round on your own PR: fix or push back with proof, and post one review (and description update) after your approval |
| [`prs`](skills/prs/SKILL.md) | Lists your open PRs and what each needs next, or the PRs waiting on your review |

**Learn and improve**

| Skill | What it does |
|---|---|
| [`correct`](skills/correct/SKILL.md) | Makes a repeated agent mistake impossible with architecture, types, a lint or a test |
| [`learn-from-prs`](skills/learn-from-prs/SKILL.md) | Mines your recent PRs for review lessons and folds them into the PR skills |
| [`retro`](skills/retro/SKILL.md) | Runs a retrospective on one session, or finds what you keep typing across many |
| [`skillevaluator`](skills/skillevaluator/SKILL.md) | Runs and interprets SkillEvaluator benchmarks for skills |
| [`handoff`](skills/handoff/SKILL.md) | Compacts the conversation into a handoff doc for the next agent |
| [`recall`](skills/recall/SKILL.md) | Briefs you on where your recent work stands, what waits on you and what is next, from session logs, live PR state and the shared record (adapted from [pstack](https://github.com/cursor/plugins/tree/main/pstack), MIT) |

</details>

<details>
<summary><b>⌨️ All commands</b></summary>

| Command | What it does |
|---|---|
| [`/ship-spec`](commands/ship-spec.md) | Builds a change and review-fixes it until no blocking findings remain, then drafts the PR |
| [`/review-loop`](commands/review-loop.md) | Reviews every open PR that requests your review and carries the `human-review` label |
| [`/address-loop`](commands/address-loop.md) | Works through your PRs that need attention, oldest first, each in its own background session |
| [`/pr-steward`](commands/pr-steward.md) | One scheduled pass over assigned PRs: triage, dispatch reviews, report blockers |

</details>

<details>
<summary><b>🤖 All subagents</b></summary>

| Agent | What it does |
|---|---|
| [`implementer`](agents/implementer.md) | Implements one scoped subtask delegated by the orchestrator |
| [`reviewer`](agents/reviewer.md) | Reviews or live-tests a change for `/orchestrate` |
| [`comment-sicko`](agents/comment-sicko.md) | A deranged comment-hater that savors deletion and condemns workaround code |
| [`review-worker`](agents/review-worker.md) | Slim agent for `/full-review`, `/review-pr` and `/address-review`: context review and proving findings, without the skill listing |
| [`review-clerk`](agents/review-clerk.md) | Cheapest agent for `/full-review`: merges findings and re-runs proofs, without edit tools or `CLAUDE.md` |
| [`pr-miner`](agents/pr-miner.md) | Read-only subagent that mines dumped PR text for review lessons without shell or write tools |

</details>

> **Meet [`comment-sicko`](agents/comment-sicko.md).** Its first words, every time it is spawned:
> *"Yes... Ha ha ha... Yes!"* Then it eats your comments and marks the code they were excusing `MUST KILL`.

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
└── .githooks/      secret guard, lint, skill and push identity checks
```

</details>

---

## 🔌 How sync works

Symlinks wherever the harness follows them, generated or merged config where it doesn't.

|                 | Skills | Commands | Agents | Workflows | Instructions | MCP |
|-----------------|:------:|:--------:|:------:|:---------:|:------------:|:---:|
| **Antigravity** | ✅ | ✅ ¹ | ✅ ¹ | — | ✅ ¹ | ✅ |
| **Claude Code** | ✅ | ✅ | ✅ | ✅ | ✅ ² | ✅ |
| **Codex**       | ✅ | — | — | — | ✅ | — |
| **Pi**          | ✅ | ✅ | — | — | ✅ ³ | ✅ |
| **OpenCode**    | ✅ | ✅ | — | — | ✅ | ✅ |

¹ Generated as a plugin, not linked. ² All four instruction files; the others get `AGENTS.md`.
³ Pi keeps an `AGENTS.md` or `prompts` it already has; sync logs a skip.

<details>
<summary><b>📍 Where everything lands</b></summary>

| Harness | Location |
|---|---|
| Antigravity | `~/.agents/skills/`, `~/.gemini/config/plugins/dot-agents/` |
| Claude Code | `~/.claude/`, `~/.claude.json` |
| Codex | `~/.codex/` |
| Pi | `~/.pi/agent/` |
| OpenCode | `~/.config/opencode/` |

`CLAUDE_CONFIG_DIR`, `CODEX_HOME` and `PI_CODING_AGENT_DIR` are honored when set.

</details>

### Do I need to re-run it?

| You changed | Re-run `./sync.sh`? |
|---|---|
| The text of a skill | **No**, it's live everywhere |
| The text of a command, subagent or instruction file | **Only for Antigravity**, live elsewhere |
| `mcp.json` | **Yes** |
| Added or removed a skill, command, subagent or workflow | **Yes**, it links the new and prunes the stale |
| Added a Claude Code hook | **Yes**, it is registered in `settings.json`. Delete the entry of a removed one there by hand |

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
| **Push identity check** (`pre-push`) | Aborts a `git push` from this checkout, from any program that runs its Git hooks, when an unpublished commit has another author email than your global `user.email` |
| **Git identity hook** (Claude Code) | Drops placeholder repo-level identities on session start, blocks setting a repo-level `user.name`/`user.email`, and blocks `git push` (also via `cd`/`-C`) when an unpushed commit has another author's email |
| **Address-review submit hook** (Claude Code) | Once `sync.sh` has registered it, asks for confirmation (`permissionDecision: "ask"`) before any Bash command that spells out `round.py post --submit`, even if `python3` or `round.py` is allowlisted, with a preview of the drafted summary and PR description. A command that only mentions it asks too. A host without this clone, only copied skills, gets no prompt |
| **Secret mention hook** (Claude Code) | Blocks a prompt that `@`-attaches a secrets file (shell rc files, `.env*`/`.envrc`, `.netrc`, `.npmrc`, cloud and kube configs, `*.pem`, private SSH keys; symlinks resolved), which would paste every secret in it into the transcript. Templates like `.env.example` pass |
| **CI** | Runs `./scripts/check.sh` on every push to `main` and every PR |

Run the full suite locally with `./scripts/check.sh`.

<details>
<summary><b>How the blocklist works</b></summary>

- Internal names come from the untracked `~/.config/dot-agents/blocked-patterns`
  (or `$DOT_AGENTS_BLOCKLIST`, falling back to `.git/info/blocked-patterns`).
- `sync.sh` sets `core.hooksPath` only when it is unset and no other Git hooks exist. An existing
  setup is kept, with a warning (see below).
- `sync.sh` mirrors the blocklist into `.git/info/blocked-patterns` (except with `--dry-run`),
  so the guards stay active even inside sandboxed commits.
- Commits **fail closed** when no blocklist is readable. On a fresh machine, set
  `DOT_AGENTS_ALLOW_NO_BLOCKLIST=1` to bypass.
- The `skillevaluator` checks (`schema,version,pii,license,unicode,quality,lint,dependency`)
  run when `skillevaluator` is on `PATH`:

  ```bash
  uv tool install --python 3.13 "skillevaluator[all]"
  ```

</details>

For a change to `sync.py`, `sync.sh` or an installed file, also run the [`verify-dot-agents`](.agents/skills/verify-dot-agents/SKILL.md) check: CI does not run it. If the change adds a new kind of installed file, a new destination or a hook on purpose, update `check_install` in the same PR. It picks up new skills, commands, agents and workflows by itself.

<details>
<summary><b>How the push identity check works</b></summary>

- It checks pushes from this checkout only. It compares the author email of each commit you send
  with your global `user.email`, exactly and case-sensitively. With that unset, a push with new
  commits is blocked.
- Global means every value Git reads at global scope: `~/.gitconfig`, `~/.config/git/config` and
  the files they include, `includeIf` too. Repo-level and `-c` values don't count, and neither does
  `author.email`. To see the value used, take the last `global` line of
  `git config --show-scope --get-all user.email` (Git 2.26+).
  With `includeIf "onbranch:..."`, push from the branch the commits were made on. A non-ASCII email
  is compared in the current `i18n.commitEncoding`, so commits made under another one are blocked.
- Commits on any remote-tracking ref count as published and are exempt. A stale or unfetched ref
  can wrongly pass or block a push: run `git fetch --prune <remote>` and push again.
- One foreign commit aborts the whole push, even on a ref the remote would reject anyway, such as a
  tag that already exists there.
- Check that it is active. The first command shows where `core.hooksPath` is set, the second
  which `pre-push` Git runs; that file must be executable.

  ```bash
  git config --show-origin --get core.hooksPath
  git rev-parse --git-path hooks/pre-push
  ```

- If you keep your own hooks, nothing in `.githooks` runs, the secret guard included. Call
  `.githooks/pre-commit`, `.githooks/commit-msg` and `.githooks/pre-push` from your hooks of the
  same name, for this repo only, and don't copy them: they load files next to themselves. Pass on
  the same arguments, replay the same stdin to both `pre-push` checks and fail if either fails.
- It guards against accidents. `git push --no-verify` or a `core.hooksPath` override skips it
  locally, a matching email is not proof of identity, and it does not see prompt attachments, API
  writes or server-side merges.
- `.githooks` is a relative path, so a push skips the check when Git doesn't find it: on a branch
  without `.githooks/pre-push`, from inside `.git/`, with `git --git-dir=...` from another directory,
  or from a subdirectory of a checkout with `core.bare=true`.
- Test it:

  ```bash
  uv run --offline --no-config --no-project python -I scripts/test_sync.py GitIdentityHookTest
  ```

</details>

---

## 🧩 Before you use it

`sync.sh` installs skills, commands, agents, Claude Code workflows and hooks, instructions and MCP servers.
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
> The hooks that `sync.sh` registers are Claude Code only. Codex, Pi, OpenCode and Antigravity get
> none of those guards, so the review skills' isolation rules are prose there. The Git hooks in
> `.githooks` work with any client, but only in this repo.

Scripts run from their skill directory. A few older examples spell out `~/.claude/skills/...`,
which only exists in a Claude Code install.

---

<div align="center">

[MIT](LICENSE) © 2026 Mathias Nielsen

`architect`, `correct`, `no-comments`, `principle-fix-root-causes`, `principle-redesign-from-first-principles` and `comment-sicko` are copied or adapted from [pstack](https://github.com/cursor/plugins/tree/main/pstack), MIT © 2026 Lauren Tan

</div>
