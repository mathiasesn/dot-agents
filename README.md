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
./sync.sh --doctor    # check what's installed, repair nothing
```

<img src="assets/sync.svg" alt="Terminal: the first sync.sh run links skills and commands into Claude Code and Codex, the second finds nothing to change" width="100%">

Only use some of them? `./sync.sh --only claude,codex`

Changing dot-agents itself? Keep this checkout on code you trust and
[try the change in a temporary home first](#try-a-change-before-it-goes-live).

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
- **You hold the button.** The workflows tell the agent to open draft PRs only, and to post to a reviewer, mark ready or merge only with your yes. Those are instructions: [Safety nets](#%EF%B8%8F-safety-nets) shows what is enforced, and [Before merging a dot-agents PR](#before-merging) is the merge check for this repo.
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
| "I'm going to bed, finish this" | [`/overnight`](skills/overnight/SKILL.md) |
| "The agent did it AGAIN" | [`/correct`](skills/correct/SKILL.md) |

You rarely need to type `/diagnose`, `/how`, `/why`, `/show-me`, `/teach` or `/blast-radius`: ask in plain words
and the agent can start them itself. Most of the others wait for you to type them.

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

**Work alone**

| Skill | What it does |
|---|---|
| [`overnight`](skills/overnight/SKILL.md) | Agrees a checkable contract with you, works alone under `/goal`, logs every decision and reports in the morning (adapted from [pstack](https://github.com/cursor/plugins/tree/main/pstack), MIT) |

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
| [`full-review`](skills/full-review/SKILL.md) | Up to six parallel reviewers, picked by the diff, among them a live tester and Codex as a second model; proves each finding with a failing run. [Its script](skills/full-review/references/contributions.md) shows which reviewers found verified bugs alone |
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
├── evals/          Evals for commands and skill comparisons (a skill keeps its own in skills/<name>/evals),
│                   and runner/, the isolated runner for live studies; never installed
├── agents/         Subagent definitions
├── instructions/   AGENTS.md, CLAUDE.md, REVIEW.md, RTK.md
├── plugins/        OpenCode plugin: Claude Code's hooks and subagents in OpenCode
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
| **OpenCode**    | ✅ | ✅ | ✅ ⁴ | — | ✅ | ✅ |

¹ Generated as a plugin, not linked. ² All four instruction files; the others get `AGENTS.md`.
³ Pi keeps an `AGENTS.md` or `prompts` it already has; sync logs a skip.
⁴ Loaded from Claude Code's folder by [`claude-compat.js`](plugins/claude-compat.js), so sync `claude` too.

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

### Try a change before it goes live

> [!WARNING]
> The links are live. Editing a skill, command or hook script in the checkout you synced from
> changes what your agents read next, committed or not. Keep that checkout on code you have
> accepted, edit in a separate worktree, and never run a real `./sync.sh` from that worktree: it
> repoints your setup, and it can set `core.hooksPath` and overwrite the blocklist mirror in the Git
> directory all worktrees share. Those Git writes can still happen with a different `HOME` or `--only`.

<details>
<summary><b>🧪 Compare a change with the accepted version in two temporary homes</b></summary>

This exports two commits without their Git metadata, syncs each into its own empty home, then edits
only the candidate and checks where the edit shows up. It starts no agent and runs no hook.

- **Needs** Bash, Git and Python 3 in `/usr/bin` or `/bin`, GNU tar, coreutils, and a `/var/tmp`
  that allows symlinks and running scripts.
- **Not a sandbox.** It runs `sync.sh` from both commits as you. Use it only for your own code, after
  reviewing it, including the installer, file paths and archive attributes. Test someone else's change
  in a disposable runner with no network, home directory, Git metadata or secrets, following
  instructions from a checkout you trust, or report it as not tested. Git commands in a worktree can
  run that worktree's hooks too.
- **Commit first.** `git archive HEAD` leaves out staged, unstaged and untracked edits, so the example
  stops when there are any. Review and commit them on the feature branch, then run it again. Files that
  Git ignores are left out without a message, although `./sync.sh` would install an ignored skill,
  command, agent or workflow. List them with `git status --short --ignored`.

Paste this at the root of the feature worktree, in a normal shell. Replace `main` if your accepted
version is another local branch or SHA.

```bash
/usr/bin/env -i PATH=/usr/bin:/bin GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null \
  EXCLUDES="$(git config --path core.excludesFile || echo "${XDG_CONFIG_HOME:-$HOME/.config}/git/ignore")" \
  bash <<'EOF'
set -euo pipefail
umask 077
fail() { echo "FAIL: $*" >&2; exit 1; }

cd "$(git rev-parse --show-toplevel)"
trusted=$(git rev-parse --verify 'main^{commit}')
candidate=$(git rev-parse --verify 'HEAD^{commit}')
echo "trusted $trusted"
echo "candidate $candidate"
dirty=$(git -c core.excludesFile="$EXCLUDES" --no-optional-locks status --short --untracked-files=all)
[ -z "$dirty" ] || fail "uncommitted changes would not be tested:
$dirty"

root=$(mktemp -d /var/tmp/dot-agents.XXXXXXXX)
[ -n "$root" ] || fail "no scratch directory"
root=$(cd "$root" && pwd -P)
echo "scratch: $root"

export_side() {
  local d=$root/$1 bad
  mkdir -p "$d/src" "$d/home" "$d/tmp"
  git archive "$2" -- . ':(exclude).claude' | tar -x -C "$d/src"
  bad=$(find "$d/src" \( -name .git -o -type l \) -print)
  [ -z "$bad" ] || fail "unexpected .git or symlink: $bad"
  echo '{"mcpServers":{"probe":{"command":"false"}}}' >"$d/src/mcp.json"
  echo 'dummy-blocked-name' >"$d/blocklist"
}

run_sync() {
  local d=$root/$1 h=$root/$1/home
  env -i PATH=/usr/bin:/bin HOME="$h" TMPDIR="$d/tmp" \
    CLAUDE_CONFIG_DIR="$h/.claude" CODEX_HOME="$h/.codex" \
    PI_CODING_AGENT_DIR="$h/.pi/agent" DOT_AGENTS_BLOCKLIST="$d/blocklist" \
    GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null \
    PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 \
    "$d/src/sync.sh" </dev/null
}

digest() { tar --sort=name --format=gnu -C "$root/$1/home" -cf - . | sha256sum; }

absent() {
  local text=$1 file=$2 rc=0
  grep -qF -- "$text" "$file" || rc=$?
  [ "$rc" -eq 1 ] || fail "found $text in $file, or could not read it"
}

skill_dirs=(.agents/skills .claude/skills .codex/skills .pi/agent/skills .config/opencode/skills)

check_side() {
  local d=$root/$1 other=$root/$2 before after extra s link
  run_sync "$1" >"$d/sync-1.log"
  before=$(digest "$1")
  run_sync "$1" >"$d/sync-2.log"
  after=$(digest "$1")
  [ "$before" = "$after" ] || fail "$1: the second sync changed the home"
  extra=$(sed -E '/^(\[[a-z]+\]|Done\.)$/d' "$d/sync-2.log")
  [ -z "$extra" ] || fail "$1: the second sync reported: $extra"
  [ ! -e "$d/home/.dot-agents-backup" ] || fail "$1: sync made a backup"
  for s in "${skill_dirs[@]}"; do
    link=$d/home/$s/plan-task
    [ "$(readlink "$link")" = "$d/src/skills/plan-task" ] || fail "wrong link: $link"
    [ -f "$link/SKILL.md" ] && [ -r "$link/SKILL.md" ] || fail "unreadable: $link/SKILL.md"
  done
  python3 -I - "$1" "$d" <<'PY' || fail "$1: check its hooks"
import json, os, re, sys
side, root = sys.argv[1:]
path, lines = f"{root}/home/.claude/settings.json", []
settings = json.load(open(path)) if os.path.exists(path) else {}
for event, entries in settings.get("hooks", {}).items():
    for entry in entries:
        for hook in entry["hooks"]:
            text = json.dumps(hook)
            for script in re.findall(r"""[^\s"'\\;&|()<>=]*/[^\s"'\\;&|()<>=]+\.(?:py|sh|js)\b""", hook.get("command", "")):
                if not (script.startswith(f"{root}/src/") and os.path.isfile(script)):
                    sys.exit(f"outside this export, or missing: {script}")
            matcher = entry.get("matcher", "*")
            lines.append(f"{side} hook: {event} {matcher} {text.replace(root, '<root>')}")
print(*sorted(lines), sep="\n")
"<root>/src/scripts/git_identity_hook.py" in str(lines) or sys.exit("git_identity_hook.py not registered")
PY
  absent "$other/" "$d/home/.claude/settings.json"
}

export_side trusted "$trusted"
export_side candidate "$candidate"
check_side trusted candidate
check_side candidate trusted

marker="marker-${root##*.}"
echo "<!-- $marker -->" >>"$root/candidate/src/skills/plan-task/SKILL.md"
for s in "${skill_dirs[@]}"; do
  grep -qF -- "$marker" "$root/candidate/home/$s/plan-task/SKILL.md" || fail "no marker: $s"
  absent "$marker" "$root/trusted/home/$s/plan-task/SKILL.md"
done
echo "OK: marker in ${#skill_dirs[@]} candidate paths, in no trusted path; second syncs changed nothing"
EOF
```

`OK` means that the `plan-task` links stay in their own export, that the `.py`, `.sh` and `.js` files
Claude Code hook commands name with a path (not a bare `hook.py`) do too, and that a second sync
changes nothing. It doesn't cover your real `mcp.json` (the example uses a dummy) or the Git hooks in
`.githooks`, and says nothing about how an agent behaves with the change. Compare the two hook lists
yourself: other paths, and hooks that differ between the sides, are listed, not treated as a failure.
Both sides must register `git_identity_hook.py`, or the example fails. If both SHAs are the same, it
only shows that the two homes are separate. The scratch directory is disposable: never sync it into
your normal home.

For a change to `sync.py`, `sync.sh` or an installed file, also run
[`verify-dot-agents`](.agents/skills/verify-dot-agents/SKILL.md).

To try an edit without committing it, keep the worktree clean and add the edit to the example, writing
under `"$root/candidate/src/"`, just before the first `check_side` call. Check that it shows up under
`candidate/home`, and report the result as `HEAD` plus that edit. The marker is a separate, later edit
that only shows the links are live.

**When the change is accepted**, update your normal checkout to it, for example by merging and
pulling. Don't link that home to the scratch copy or copy its settings or marker over.

1. Linked files, and hook scripts already registered at the same path, change on the next file read.
   Whether a running session notices depends on the client.
2. Before a re-run, delete by hand the MCP servers that were removed and the Claude Code hook entries
   that were removed or changed. Sync leaves those in place, even when a hook's matcher changed.
3. For anything the [table above](#do-i-need-to-re-run-it) marks for a re-run, or if
   `scripts/sync.py` changed, run `./sync.sh --dry-run`, then `./sync.sh`, from that checkout in your
   normal shell. A rename counts as a removal plus an addition. For Antigravity only the skills are
   live: its plugin manifest, MCP config, rules, commands and agents are generated.

</details>

### Nothing gets lost

Any real file or directory that sync replaces goes to `~/.dot-agents-backup/<timestamp>/` first
(paths outside `~` go under `_abs/`). A replaced symlink is logged with its old target.
Sync refuses to write anything when a directory it manages is a file, is a dangling or looping
link, or leads into another dot-agents checkout. It also refuses when a config or generated file it
writes is not a regular file, such as a directory or `/dev/null`, or is a link that leads there,
under a file or through a looping folder. The same goes for a locked or read-only folder that it would
have to read or write in; one that is already up to date is fine. Sync also refuses when it can't make
a backup, for example because `~/.dot-agents-backup` is a broken link. A config link that is itself
part of a loop, or points at one, is replaced by a regular file.

It also refuses when a generated Antigravity folder or file under
`~/.gemini/config/plugins/dot-agents/` leads into this checkout or cannot be read, or when cleaning
one of its folders would move a dot-agents checkout. The same goes for a folder linked to where sync
keeps live links, such as `~/.agents/skills/` or `~/.claude/agents/`: those links are meant to point
here, generated files are not. To recover from an overlap, stop syncing, keep the checkout and
the backups, and move only the unsafe link aside, not its target (with no link, move the plugin
directory and the checkout apart). Compare any missing or edited originals with
`~/.dot-agents-backup/<timestamp>/` and restore them, since Git alone misses uncommitted work. If
you synced more than once with the link in place, later backups can hold already rewritten copies:
take each file from the earliest backup made after the link was added. Links that sync removed
(`unlink stale` in its output) are not in the backup; recreate them. Then move aside every file
and folder in the checkout that an earlier sync generated (untracked in `git status` and not yours),
such as `skills/ship-spec/`, `commands/reviewer.md` or `agents/AGENTS.md`: the next sync would
install them. Then preview and sync. Known gaps: a generated file linked to anywhere else is still
written through the link; a checkout more than one level down in a cleaned folder is not noticed;
and if you keep part of a skill (not the whole skill) outside the checkout and link it back, that
part is not protected.

### Is it working?

`--dry-run` previews the writes sync proposes. `--doctor` checks whether what is installed
works: the linked and generated files, the config sync manages, Claude Code's hooks and their
scripts, and the [private files](#-before-you-use-it) some workflows need. It checks all five
harnesses, or those in `--only`, honoring `CLAUDE_CONFIG_DIR`, `CODEX_HOME` and
`PI_CODING_AGENT_DIR`. A harness that isn't installed is an error, so name the ones you use.

```text
ERROR codex: not installed — run ./sync.sh --only codex
ERROR claude: Git identity hook — restore scripts/git_identity_hook.py (a readable file)
WARN claude: learn-from-prs Tier 3 staging unavailable — supply ~/.claude/evals/stage.sh
```

- `PASS`: what was checked is in order. `WARN`: a workflow lacks something, hooks are switched
  off, or an item is not verified, such as a dynamic or custom shell command. `ERROR`: the
  installation is broken.
- Exit code `0` means passes and warnings only, `1` at least one error, and `2` a usage error,
  such as an unknown harness or `--doctor` with `--dry-run`.
- Everything is compared with the checkout you run it from, so an install from a second checkout
  is reported as a mismatch. Generated Antigravity files are the exception: they are checked for
  presence and structure, not freshness.

It repairs nothing, runs no hooks or Git, uses no network and prints no config values. A link
reached through a linked parent directory counts as correct. A `PASS` does not certify that a
client loaded or ran anything.

---

## 🛡️ Safety nets

An instruction asks a model to do something. It stops nothing if the model ignores it. What can
step in depends on what you sync:

- **`./sync.sh --only claude`** installs the instructions and registers this repo's hook commands in Claude
  Code's user settings. They also apply in **your other repos**, as long as hooks are enabled and this
  checkout's scripts are there: a missing script is skipped, not an error.
- **`./sync.sh --only codex`** installs skills and `AGENTS.md`, and no client hook. **Pi and
  Antigravity** get [their own mix of files](#-how-sync-works), also without client hooks. Syncing one of
  them later leaves existing Claude Code hooks in place.
- **`./sync.sh --only opencode`** installs a plugin for OpenCode 2 that runs the shell and prompt hooks in
  Claude Code's user settings, yours included. Without those settings it guards nothing, and
  `opencode --auto` approves what a hook only asks about.
- **Any real sync from a Git checkout**, whichever harness you pick, also turns on the Git hooks in
  `.githooks`, unless you have your own. They cover commits and pushes in **dot-agents only**, from an
  agent or a terminal, and `--no-verify` skips them ([more limits](#push-identity-check)). `--dry-run`,
  `--doctor` and an export without `.git` don't turn them on.

<a id="claude-agents-md"></a>
Installed doesn't mean loaded. By default Claude Code reads the synced `~/.claude/AGENTS.md` only when you work
under your home directory with no project `CLAUDE.md` or `CLAUDE.local.md` there or above
([docs](https://code.claude.com/docs/en/memory#agents-md)).

This is what the repo supplies, not everything your client or GitHub can do.

| Safeguard | Trigger | What happens | Where it applies | Source and [check](#check-a-safeguard) |
|---|---|---|---|---|
| **Manual-only skills** | A model wants to start a marked skill on its own | **Client setting:** asks the client not to start it. Not access control: the model can still read the file | Claude Code and Codex, each with its own flag. Unverified in Pi, OpenCode and Antigravity. For Antigravity, sync drops the flag when it turns commands into skills. Not every skill is marked | [Claude Code flag](skills/full-review/SKILL.md), [Codex flag](skills/full-review/agents/openai.yaml) · check 1 |
| **Secret mention hook** | You send a prompt that `@`-attaches a file | **Blocks** the prompt when the path, symlinks resolved, is on a fixed list of names, such as `.bashrc`, `.env`, `.env.local`, `.env-prod`, `.netrc`, `.npmrc`, `.aws/credentials`, files directly in `~/.kube/`, `*.pem`, `id_rsa` and most files under `.ssh/`, also with a line range (`.env#L1-20`) or a common backup suffix (`.env.bak`), or when the file holds a private key (it reads the first MiB). Templates like `.env.example` and other names pass. Doesn't look for other secrets in the file, or see pasted text or files the agent reads | Claude Code, any repo | [`secret_mention_hook.py`](scripts/secret_mention_hook.py) · check 2 |
| **Secret guard** | `git commit` (`pre-commit`, `commit-msg`) and `git push` (`pre-push`) | **Blocks** when an added line, a new file name or the message matches a generic secret shape or an internal name, or when no valid blocklist is readable (a missing one can be [bypassed](#blocklist)). The push scans every commit that is new to that remote, so it also covers merges, rebases and cherry-picks. It has [known gaps](#blocklist) | Git hooks, dot-agents only | [`pre-commit`](.githooks/pre-commit), [`commit-msg`](.githooks/commit-msg), [`pre-push`](.githooks/pre-push), [`patterns.sh`](.githooks/patterns.sh) · check 3 |
| **Commit checks** | `git commit` (`pre-commit`) | **Blocks** when a check for the staged files fails: unit tests, `ruff`, `shellcheck`, offline `skillevaluator tier1`. **Warns** and skips a check when `ruff`, `shellcheck`, `skillevaluator` or `node` isn't installed; without `uv` it skips only the `orchestrate` tests | Git hooks, dot-agents only | [`pre-commit`](.githooks/pre-commit) · `./scripts/check.sh` |
| **Git identity hook** | Session start, and each Bash command | Session start: **removes** a placeholder repo-level identity, **warns** without a global email. Bash: **blocks** recognized repo-level `user.name`/`user.email` writes, and a recognized `git push` (also via `cd`/`-C`) of unpushed commits with another author's email. Without a global email it skips the author check. Doesn't check commits | Claude Code, any repo | [`git_identity_hook.py`](scripts/git_identity_hook.py) · check 4 |
| **Push identity check** | `git push` (`pre-push`) | **Blocks** the whole push when an unpublished commit has another author email than your global `user.email`, or when that is unset and the push has unpublished commits. Not authentication, and doesn't see API writes or server-side merges | Git hooks, dot-agents only, from any program that runs them | [`pre-push`](.githooks/pre-push), [`git_identity_hook.py`](scripts/git_identity_hook.py) · check 5 |
| **Draft PRs only** | An agent opens a PR | **Instruction only**: open it as a draft, you mark it ready. No hook here checks that | Harnesses that load `AGENTS.md` ([Claude Code: not always](#claude-agents-md)); `/ship-spec` where commands are installed | [`AGENTS.md`](instructions/AGENTS.md), [`/ship-spec`](commands/ship-spec.md) · read them |
| **Your yes before a merge** | An agent wants to merge | **Instruction only**: ask first. `/ship-spec` never merges, and its go-ahead to push a task branch isn't one to merge. No hook here checks `gh pr merge` | Same as above | [`AGENTS.md`](instructions/AGENTS.md), [`/ship-spec`](commands/ship-spec.md) · read them |
| **Address-review submit hook** | A Bash command that spells out `round.py post --submit`, even just to mention it | **Asks** you to confirm, even if `python3` or `round.py` is allowlisted, with a preview of the drafted summary and PR description when it can read them. Not a guard for other GitHub commands | Claude Code, any repo. Copied skills without this clone get no prompt | [`address_review_post_hook.py`](scripts/address_review_post_hook.py) · check 6 |
| **UI screenshot hook** | `gh pr create` | **Blocks** when the PR changes UI files (`.vue`, `.tsx`, `.css`, `.html` and the like, tests and fixtures aside) and its description has no attached or linked image, and no `Screenshots: n/a, <reason>` or `Screenshots: NOT DONE, <reason>`. **Warns** when it can't tell which files changed. Checks that an image is there, not what it shows. Doesn't see later edits, API calls, PRs opened in the browser, or a call inside a script file or `eval`. Attaching needs `gh` 2.99 or newer | Claude Code, any repo | [`ui_screenshot_hook.py`](scripts/ui_screenshot_hook.py) · check 9 |
| **Repeated-mistake lint** | The lint group of `./scripts/check.sh`, locally and in CI | **Fails** on a test file that `check.sh` or the pre-commit hook never runs; `uv run` of our own scripts without `--no-config`, `--no-project` (for non-`--script` calls) and `--directory /` or an explicit `--python` path (uv otherwise reads settings and `.venv` from the current folder); git file lists without `-z` or `core.quotePath=false`; a plain-`python3` script that does not load on Python 3.9. It reads text, so a command built up in variables gets past it | dot-agents only | [`lint_repo.py`](scripts/lint_repo.py) · `./scripts/check.sh lint` |
| **CI** | Every PR, and every push to `main` | **Reports** a failed `./scripts/check.sh`, or a failed [`verify-dot-agents`](.agents/skills/verify-dot-agents/SKILL.md) run (job `verify-install`), after the code is on GitHub. Unlike a local run, it fails when `skillevaluator` is missing, so every top-level skill gets the Tier 1 checks. Stops no local action, and green is not your consent | This repo on GitHub | [`check.yml`](.github/workflows/check.yml), [`check.sh`](scripts/check.sh) · read the job log |
| **Verification report** | Every PR | **Reports** in the PR's Actions summary which files that define or approve "passing" changed. Not a check: it never blocks a merge | This repo on GitHub | [`verification_changes.py`](scripts/verification_changes.py) · [merge check](#before-merging) · [run it locally](#verification-report) |
| **Server rules** | A merge or a push on GitHub | **Set on GitHub**, not by sync or by having a workflow. Can require a PR, passing checks or approvals | The repo and branch they are set on | Check 7 |

Run the full suite locally with `./scripts/check.sh`, or only some groups with, say,
`./scripts/check.sh lint sync`. The lint group needs GNU grep (`grep -P`) and Python 3.9
(`uv python install 3.9`). CI runs each group on
its own machine, and `verify-dot-agents`, which is not part of the local suite, on another. The
ship-spec groups check the eval's fixture and grader with a scripted agent: the grader accepts a
good record and rejects each broken one. It does not show that a model follows `/ship-spec`; see
[evals/ship-spec/EVAL.md](evals/ship-spec/EVAL.md).

**Completion checks are opt-in.** Sync keeps your existing `Stop` hooks, installs no global
completion check and doesn't run the test suite. If a project needs a check when the agent stops,
add it to that project yourself, and only for code you trust. Keep it narrow, give it a time limit
and let it accept tests that are meant to fail, as in the first step of tests-first work. Don't
assume that a hook runs inside the shell sandbox.

Checks run in three other places. In any project, `/orchestrate` and `/ship-spec` end with an
explicit step where the agent runs the CI commands (`orch finish` only prints the workflows, so its
output is not a passing suite). In this repo only, the pre-commit hook picks checks by staged path,
and CI runs whether or not an agent stopped. Sync doesn't make CI a required check: that is a
repository rule.

<a id="check-a-safeguard"></a>
<details>
<summary><b>Check a safeguard without real secrets or a real push</b></summary>

1. `full-review` has both flags (linked in the table), [`plan-task`](skills/plan-task/SKILL.md) has neither. The
   `manual-only skills` section of [`check.sh`](scripts/check.sh) fails when a skill has one
   flag but not the other. It doesn't check commands or what a client does. To see which skills Claude
   starts on its own, run [`evals/auto-trigger/run.py`](evals/auto-trigger/run.py). It uses your subscription.
2. `SyncTest.test_secret_mention_hook`. Never try it with a real secrets file.
3. `HookTest.test_pre_commit`, `HookTest.test_pre_commit_fail_closed_and_git_info_mirror`,
   `HookTest.test_commit_msg` and `GitIdentityHookTest.test_pre_push_scans_outgoing_commits`. The commit hooks print the lines they matched, so use made-up data only.
4. `GitIdentityHookTest.test_session_start_drops_placeholder_identity`,
   `GitIdentityHookTest.test_repo_identity_config_denied` and
   `GitIdentityHookTest.test_push_blocked_for_other_author`.
5. `GitIdentityHookTest.test_terminal_push_after_sync` syncs only Codex, then pushes to a local bare
   repo with and without the hook.
6. `AddressReviewPostHookTest.test_asks_with_preview_on_submit_forms` and
   `AddressReviewPostHookTest.test_allows_readonly_stage_only_and_unrelated_commands`.
7. Read the active rules of a branch. This changes nothing:

   ```bash
   gh api 'repos/{owner}/{repo}/rules/branches/main'
   ```

   Write a `/` in a branch name as `%2F`. Classic branch protection is separate and not listed there.
   An error or an empty list means "unknown", not "unprotected".
8. For how sync sets the hooks up: `SyncTest.test_hooks_wired_once`,
   `SyncTest.test_missing_hook_script_blocks_nothing` (a missing script is skipped) and
   `SyncTest.test_preserve_git_hooks` (your own Git hooks are kept).
9. `UiScreenshotHookTest.test_ui_change_needs_a_screenshot_or_a_reason` and
   `UiScreenshotHookTest.test_only_real_calls_count`.

The tests are in [`scripts/test_sync.py`](scripts/test_sync.py). Run them from the repo root, in an empty
environment with a temporary home. One command takes several names:

```bash
env -i PATH="$PATH" HOME="$(mktemp -d)" GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null UV_PYTHON_INSTALL_DIR="$(uv --no-config python dir)" \
  uv run --offline --directory / --no-config --no-project --python '>=3.11' python -I "$PWD/scripts/test_sync.py" SyncTest.test_secret_mention_hook
```

They run the hook scripts on made-up input and launch no harness. For what sync installs, use the
[verification map](.agents/skills/verify-dot-agents/features/README.md#which-check-for-which-change).

</details>

<a id="blocklist"></a>
<details>
<summary><b>How the blocklist works</b></summary>

- Internal names come from the untracked `~/.config/dot-agents/blocked-patterns`
  (or `$DOT_AGENTS_BLOCKLIST`, falling back to `.git/info/blocked-patterns`).
- `sync.sh` sets `core.hooksPath` only when it is unset and no other Git hooks exist. An existing
  setup is kept, with a warning (see below).
- `sync.sh` mirrors the blocklist into `.git/info/blocked-patterns` (except with `--dry-run`),
  so the guards stay active even inside sandboxed commits. Linked worktrees share both, so
  [don't sync from a feature worktree](#try-a-change-before-it-goes-live).
- Commits **fail closed** when no blocklist is readable. On a fresh machine, set
  `DOT_AGENTS_ALLOW_NO_BLOCKLIST=1` to bypass.
- Each line is one extended regex (`grep -E`) without backreferences, and `#` starts a comment line. An invalid
  line **blocks** every commit, and every push that sends new commits, until you fix it.
- `sync.sh` creates the mirror. After that, each commit, and each push with new commits, updates it from your home
  blocklist, unless that is empty or unreadable or `DOT_AGENTS_BLOCKLIST` is set. A blocklist without names counts as missing.
- The push check names each commit that matches, not the text. Rewrite that commit: removing the text in a later
  one still publishes it. Only commits that the remote you push to already has are skipped. The first push to a new
  remote scans the whole history, and so does each push to a URL, or to a push URL other than the one you fetch from.
- Known gaps, not a complete list:
  - Commits the remote already has, or had at the last fetch: after `git remote set-url`, run `git fetch --prune` first.
  - Author and committer names and emails, annotated tag messages, tags that point
    at a file instead of a commit, and branch and tag names.
  - `git commit` itself skips message lines that start with `#`. The push scan catches the ones Git keeps.
  - Names you added since the mirror was last updated, when a sandbox hides your home blocklist.
  - A binary file that a merge itself changed is scanned whole, so text in it that was already published blocks too.
  - Anything pushed with `--no-verify`, or from a checkout whose Git hooks are off.
- The `skillevaluator` checks (`schema,version,pii,license,unicode,quality,lint,dependency`)
  are optional locally. If the CLI is missing, local checks warn and skip them.
  To match CI without model credentials:

  ```bash
  uv tool install --python 3.13 'skillevaluator[security]==1.4.0'
  skillevaluator health-check --tier 1 --checks dependency
  REQUIRE_SKILLEVALUATOR=1 ./scripts/check.sh
  ```

</details>

For a change to `sync.py`, `sync.sh` or an installed file, also run the [`verify-dot-agents`](.agents/skills/verify-dot-agents/SKILL.md) check before you push. CI runs it on every PR and every push to `main`, and the `check` job fails unless it passes. The log of the `verify-install` job names what failed: `verdict: broken` (exit 1) means that the install did not match what the check expects, that the check could not clean up or write its report, or that the run stopped early, in which case a `BROKEN:` line names the cause, such as an invalid `mcp.json`; `verdict: blocked, not tested` (exit 2) means that the test could not run, so the install is untested. The `BLOCKED:` line names the cause, which can be the PR itself, such as a removed source directory or a committed `.env`. The log doesn't show the error output of a crashed `./sync.sh`. For your own code, run the `./sync.sh --dry-run` command from the skill's [Evidence](.agents/skills/verify-dot-agents/SKILL.md#evidence) section in an export. If it passes, run the same command there without `--dry-run`, keeping the empty environment and temporary `HOME`. If only `(positive)` or `(negative)` steps fail, the crash may need the config files that `verify.py` seeds, so a clean run of either command doesn't rule it out. If the change adds a new kind of installed file, a new destination or a hook on purpose, update `check_install` in the same PR. It picks up new skills, commands, agents and workflows by itself.

<a id="push-identity-check"></a>
<details>
<summary><b>How the push identity check works</b></summary>

- After this check, the same hook runs the [secret guard](#blocklist) on the outgoing commits.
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
  env -u VIRTUAL_ENV -u CONDA_PREFIX uv run --offline --directory / --no-config --no-project python -I "$PWD/scripts/test_sync.py" GitIdentityHookTest
  ```

</details>

<a id="before-merging"></a>
### Before merging a dot-agents PR

Use this quick check on every PR in this repo, including your own; do a focused diff review only
when warranted. It is a documented human check that GitHub does not enforce and that can be skipped.
A PR can edit the workflow, reporter, tests or this text, so follow the copy on `main`.

1. **Check the revision.** Open the PR's latest applicable Actions `check` run, then its `report`
   job summary under **Verification and approval changes** (the `check` job only aggregates job
   results). Match `head` to the current PR tip (not a synthetic merge commit or a push run) and
   verify `Fork` is the merge base with the PR's current target branch (not necessarily the latest
   base tip, and not an earlier base branch). Recheck after a push, conflict resolution or changed
   comparison base; a superseded run is not evidence for the new diff. Changing a PR's base branch
   without a new push does not trigger a new `check` run, so run Step 4's trusted-copy recipe or
   recheck after a new push.
2. **Scan the actual changed file list too.** Use the report as an index, not a verdict. `No watched
   changes` with no sensitive paths in **Files changed** needs only ordinary review. Read **Files
   touched** as well as **Observations** and **Changed expectations**: a workflow or permission edit
   may raise no warning, and a touched file alone does not prove a weaker check. Look for removals,
   renames, disabled or neutralized invocations and indirect changes outside watched paths (see
   [how the verification report works](#verification-report) for what it watches and its limits):
   - **Checks, test selection, hooks or graders:** what still catches the old failure?
   - **Expectations:** compare old and new behavior, why it changed and the previous check's result
     or equivalent evidence.
   - **Approvals:** who or what may now act without asking?
3. **Resolve uncertainty.** `unknown` does not mean passed. The reported `Reason` and `Previous
   check rerun` come from the optional first-line `Verification change:` declaration
   (author-reported and PR-wide); editing the PR body does not refresh a finished run, and new
   commits can leave the declaration stale. Ask for missing evidence when material. An intentional
   test correction can legitimately fail the old check; a new test or touched file needs no extra
   attestation if the diff already settles it.
4. **Don't rely on the PR to judge its own reporter.** If the summary is missing, unavailable
   (`Report unavailable — inspect the PR diff`), stale, omitted or inconsistent — or if the PR
   changes the workflow, reporter or watch rules — inspect the current diff independently and use
   the **Trusted-copy recipe** under [How the verification report works](#verification-report)
   (under **Limits**). Run only the trusted script against Git objects, never the PR's code, and
   inspect omitted items directly with Git. If the comparison cannot be reconstructed, do not infer
   safety from the absence of warnings.
5. **Decide.** Hold if a lost check, changed expectation or broader permission is unexplained, its
   replacement is unproven, or the relevant diff cannot be verified. Otherwise return to ordinary
   CI, conversation and human merge checks. Neither a green `check` nor this checklist authorizes an
   agent to merge.

<a id="verification-report"></a>
<details>
<summary><b>How the verification report works</b></summary>

On a PR, open the `check` workflow run in Actions and read the summary of its `report` job, under
**Verification and approval changes**. To get the same report locally from a trusted checkout, pass
two full commit IDs from a clone with full history (for an untrusted PR, or one that changes the
workflow, reporter or watch rules, use **Trusted-copy recipe** under **Limits** below instead of
running the checked-out script):

```bash
python3 -I scripts/verification_changes.py "$(git rev-parse origin/main)" "$(git rev-parse HEAD)"
```

It compares the merge base of the two commits with the second one. It watches:

- **Checks:** workflows, git hooks, `scripts/check.sh`, `scripts/lint_repo.py`, Ruff and ShellCheck
  configs, test scripts, the fanout workflow and its harness, the `verify-dot-agents` check and the
  report script.
- **Evaluations:** `skills/<name>/evals/` and `evals/<name>/`.
- **Approval:** Claude Code hooks, `sync.py`, the agent and review instructions, commands, review
  subagents, each skill's `openai.yaml`, and the instructions and main scripts of the skills that
  plan, review or post.

The exact list is `WATCHED` in the script.

Limits:

- It is a report, not a required check. It never blocks a merge.
- A touched file does not mean a weaker check. Read the diff.
- It only matches text. In `check.sh` it reads the first command of a line and looks for the script
  that `run_py`, `python`, `node` or `uv run` starts. A call that is kept but neutralised (say with
  `|| true`) is not noticed. A quoted variable counts as the script, so in `run_py "$mode" a.py` it
  does not see `a.py`.
- Git guesses renames. A heavily rewritten file can show as deleted and added.
- **Trusted-copy recipe:** a PR can change the workflow, watch rules or report script itself, or the
  hosted summary can be missing, stale or unavailable. Extract the default branch's copy into a
  temporary file outside the checkout, stop if extraction fails, and run only that trusted script
  against Git objects (never execute the PR's code) with verified full base and head commit IDs from
  a clone with full history:

  ```bash
  trusted="$(mktemp)" &&
    git show origin/main:scripts/verification_changes.py > "$trusted" &&
    python3 -I "$trusted" <base-sha> <head-sha>
  ```

  Without `GITHUB_EVENT_PATH`, local `Reason` and `Previous check rerun` show `unknown`. If the
  report omits files or details to stay within its size budget, inspect those items directly with
  `git diff`: re-running the same bounded script can omit them again.

When evaluation expectations change, the report shows a reason and whether the previous check was
rerun. Both are `unknown` unless the PR description starts with this line, not indented. Anywhere else
it is not read, because Markdown or HTML above it could hide it from readers:

```text
Verification change: reason=test-correction; previous-check=rerun-passed
```

- `reason`: `test-correction`, `requirement-change` or `coverage-expansion`.
- `previous-check`: `rerun-passed`, `rerun-failed`, `not-rerun` or `unknown`.

Use one such line per PR. The report marks it as author-reported for the whole PR and does not
verify it. Put mixed reasons and details in the PR's Evidence section. Editing the PR body does
not refresh a finished run.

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
`address-review` or `learn-from-prs`. Most stop and name a missing file; some only skip the step
that needs it.

[`./sync.sh --doctor --only claude`](#is-it-working) reports which of these files are missing and
which workflow each affects. That is a warning, or an error when a registered hook points at the
missing file. It looks under the literal `~/.claude`, even with `CLAUDE_CONFIG_DIR` set.

> [!WARNING]
> The hooks that `sync.sh` registers run in Claude Code, and in OpenCode 2 through a plugin. Codex, Pi
> and Antigravity get none of those guards, so the review skills' isolation rules are prose there. The Git hooks in
> `.githooks` work with any client, but only in this repo.

Scripts run from their skill directory. A few older examples spell out `~/.claude/skills/...`,
which only exists in a Claude Code install.

---

<div align="center">

[MIT](LICENSE) © 2026 Mathias Nielsen

`architect`, `correct`, `no-comments`, `principle-fix-root-causes`, `principle-redesign-from-first-principles` and `comment-sicko` are copied or adapted from [pstack](https://github.com/cursor/plugins/tree/main/pstack), MIT © 2026 Lauren Tan

</div>
