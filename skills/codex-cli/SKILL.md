---
name: codex-cli
description: Use OpenAI's Codex CLI (`codex` / `codex exec`) as a delegate coding agent or independent second opinion — to implement a scoped task, review a plan or diff, get advisory input on a decision, or run scripted/CI-style automation. Trigger whenever the user asks to "use Codex," "delegate to Codex," "get a second opinion from Codex/GPT," "have Codex review this," or wants a multi-agent workflow where a different model checks or implements alongside Claude. Also use this whenever Codex CLI flags, sandbox modes, config, or `codex exec` behavior need to be looked up rather than guessed.
argument-hint: "<what you want Codex to do — implement, review, or advise on>"
---

# Using Codex CLI

Codex CLI is OpenAI's terminal coding agent (`codex`). This skill covers driving it **non-interactively** (`codex exec`) so it can be delegated to as a sub-agent — for implementation, review, or advisory second opinions — the same way you'd invoke any other tool, with full control over sandboxing and session state.

**Golden rule: sandboxing settings are safety-relevant, not just plumbing.** Default to the least-privileged option that can do the job (`read-only` for anything that only needs to look at code). Never pass `--dangerously-bypass-approvals-and-sandbox`/`--yolo` or `--sandbox danger-full-access`, and never widen an already-running project's sandbox level, without first confirming with the user (use your environment's multiple-choice question tool if you have one). Treat "grant Codex write access" and "grant Codex network access" as decisions the user makes, not defaults you pick.

---

## Step 0: Confirm Codex is available and authenticated

```bash
codex --version
codex login status   # exits 0 if credentials are present
```

If not installed: `npm install -g @openai/codex`, `brew install --cask codex`, or the platform installer at `https://chatgpt.com/codex/install.sh`. If not authenticated, run `codex login` (opens a ChatGPT OAuth flow; add `--device-auth` on headless machines) or pipe an API key: `printenv OPENAI_API_KEY | codex login --with-api-key`.

Codex requires a Git repository by default (a safety check against destructive changes in random directories). Pass `--skip-git-repo-check` only when you're deliberately working outside one.

---

## Core model: interactive vs. non-interactive

- **`codex`** (no subcommand) launches the interactive TUI — a human sits with it. Not what this skill is for.
- **`codex exec`** (alias `codex e`) runs one turn non-interactively and exits — this is the delegation primitive. It never pauses to ask a human for approval (there's no one to ask), so the sandbox policy is the *only* guardrail on what its commands can touch — one more reason to choose it deliberately. It streams progress to `stderr` and prints only the final assistant message to `stdout`, so it composes cleanly with pipes:

```bash
codex exec "summarize the repo structure and list the top 5 risky areas"
```

```bash
npm test 2>&1 | codex exec "summarize the failing tests and propose the smallest fix" | tee test-summary.md
```

Every `codex exec` call is its own session with its own thread; use `codex exec resume` (see below) to continue one across multiple calls.

---

## Sandbox model — read this before running anything

| Flag | Values | What it controls |
|---|---|---|
| `--sandbox, -s` | `read-only` \| `workspace-write` \| `danger-full-access` | What model-generated shell commands are allowed to touch. Defaults to whatever the user's `config.toml` says — so **always pass it explicitly** when delegating; don't assume the default is read-only. |
| `--dangerously-bypass-approvals-and-sandbox`, `--yolo` | boolean | Removes sandboxing (and approvals) entirely. Only appropriate inside an already-isolated environment (dedicated container/VM). |
| `--add-dir` | path (repeatable) | Grants write access to additional directories without widening the whole sandbox to `danger-full-access`. Prefer this over escalating the sandbox policy when Codex just needs one extra folder. |

`--search` (live web search instead of cached) is a **top-level** flag: `codex --search exec ...`. `codex exec --search` is rejected. It adds input that arrives over the network, so mention it to the user for write-capable runs.

(`--ask-for-approval, -a` exists but is a *global* flag on `codex`, aimed at interactive runs — `codex exec` effectively runs with approvals off regardless. Don't pass it after `exec`; if a version or config ever demands it, use `codex -a never exec ...` or `-c approval_policy=never`.)

Decision guide:
- **Read/review/ask tasks** (nothing should change on disk): `--sandbox read-only`.
- **Implementation tasks** (Codex should edit files, run lint/build in the workspace): `--sandbox workspace-write`. Still can't reach the network or touch paths outside the workspace unless you add them.
- **Anything broader**: stop and ask the user first, with options along the lines of: "Grant workspace-write only (recommended)" / "Grant the specific extra access needed (I'll specify)" / "Cancel — don't run this".

Stick to `--sandbox`. The beta permission-profile system (`default_permissions`) does not combine with it, and `--sandbox` wins.

---

## Running a one-shot task

```bash
codex exec --sandbox read-only "explain how auth is implemented in this repo"
```

Useful flags for one-shot runs:
- `--cd, -C <path>` — set the working directory before Codex starts.
- `--model, -m <name>` — override the configured model for this run.
- `--profile, -p <name>` — layer `$CODEX_HOME/<name>.config.toml` on top of the base config.
- `--image, -i <path[,path...]>` — attach images to the prompt.
- `--output-last-message, -o <path>` — also write the final message to a file (handy for downstream scripting).
- `--ephemeral` — don't persist session rollout files to disk, for throwaway one-offs (note: an ephemeral session can't be resumed later).
- `-c, --config key=value` — inline config override (repeatable), e.g. `-c model_reasoning_effort=high`.
- `-` as the prompt — read the prompt itself from stdin, for long or generated prompts: `cat prompt.md | codex exec -`.

---

## Getting machine-readable output

Add `--json` (alias `--experimental-json`) to get newline-delimited JSON events on `stdout` instead of formatted text — parse this when a calling script/agent needs to react to what Codex did, not just read its final answer.

Event types: `thread.started`, `turn.started`, `turn.completed`, `turn.failed`, `item.*` (agent messages, reasoning, command executions, file changes, MCP tool calls, web searches, plan updates), `error`.

```
{"type":"thread.started","thread_id":"0199a213-81c0-7800-8aa1-bbab2a035a53"}
{"type":"turn.started"}
{"type":"item.completed","item":{"id":"item_3","type":"agent_message","text":"..."}}
{"type":"turn.completed","usage":{"input_tokens":24763,"output_tokens":122}}
```

To pull just the thread ID for later resuming: `jq -r 'select(.type=="thread.started") | .thread_id'`.

**Need a specific final shape instead of free text?** Use `--output-schema <schema.json>` — Codex validates its final response against the JSON Schema and you get structured output directly, no parsing the prose:

```bash
codex exec "extract project metadata" --output-schema ./schema.json -o ./out.json
```

---

## Resuming a session

Non-interactive runs can be continued instead of starting fresh — useful for multi-step delegation (implement batch 1, then batch 2 with context retained) or iterative review loops (request changes, fix, re-review):

```bash
codex exec "review this diff for race conditions"
codex exec resume --last "fix the issues you found, then re-check"
# or resume a specific thread:
codex exec resume <SESSION_ID> "..."
```

`--last` scopes to the most recent session **in the current working directory**; add `--all` to search across all directories. Only the conversation context carries over, so re-specify flags on each call. `--sandbox`, `-C`, `--add-dir`, `--color`, `-p` and `--oss` are exec-level only and must go **between `exec` and `resume`** (e.g. `codex exec --sandbox read-only resume <SESSION_ID> "..."`). `--json`, `-o`, `-m`, `--ephemeral`, `--output-schema` and `--skip-git-repo-check` work in either position.

### Bundled helper for label-based sessions

For workflows that need a durable, named thread per target (a plan file, a review topic, a bug label) rather than relying on `--last`, use the bundled script instead of hand-rolling thread-ID bookkeeping. It lives at `scripts/codex_session.sh` **inside this skill's directory** — resolve it from the skill's location, not your current working directory:

```bash
SKILL_DIR=<directory containing this SKILL.md>
STATE="$(git rev-parse --path-format=absolute --git-common-dir)/codex-sessions"   # inside .git: never shows as untracked
bash "$SKILL_DIR/scripts/codex_session.sh" start  --state-dir "$STATE" --sandbox read-only  my-review "review docs/plan.md for correctness"
bash "$SKILL_DIR/scripts/codex_session.sh" resume --state-dir "$STATE" --sandbox read-only  my-review "also check error handling"
bash "$SKILL_DIR/scripts/codex_session.sh" show   --state-dir "$STATE" my-review
bash "$SKILL_DIR/scripts/codex_session.sh" reset  --state-dir "$STATE" my-review
```

It stores `<state-dir>/<key>.{thread,last.txt,events.ndjson}` per target, where the key is the sanitized target (real paths resolve to absolute form first, so the same file always maps to the same key) plus a short checksum so distinct targets can never collide. `start` fails with exit code 2 if a session already exists for that target — resume or reset it instead of silently overwriting. It requires `jq`, accepts `--model` and `--effort` overrides on both `start` and `resume`, and honors Codex's git-repository safety check by default — pass `--skip-git-repo-check` explicitly if the work is deliberately outside a repo.

---

## Common delegation patterns

In the examples below, `codex_session.sh` means the bundled script invoked via its full path as shown above.

### 1. Delegate implementation of a scoped task
```bash
bash "$SKILL_DIR/scripts/codex_session.sh" start --state-dir "$STATE" --sandbox workspace-write \
    feature-x "Implement the plan in docs/1-plans/feature-x.md. Do not touch unrelated files. Report what changed and what's left."
```
Read the report yourself and fix small issues directly rather than round-tripping every nit back to Codex — resume only for genuinely new scope (the next batch, a large leftover item).

### 2. Get an independent review (plan or diff)
For a **diff**, use the built-in reviewer:
```bash
codex exec --sandbox read-only review --uncommitted        # or --base main, or --commit <sha>
```
For a **plan** or a custom prompt, use the session script:
```bash
bash "$SKILL_DIR/scripts/codex_session.sh" start --state-dir "$STATE" --sandbox read-only \
    plan-review "Review docs/1-plans/feature-x.md for correctness, missing edge cases, and risk. End your answer with one of: APPROVED / REQUEST_CHANGES / NEEDS_REWORK."
```
Asking the model to end with an explicit verdict tag (in your prompt, since Codex has no built-in verdict system) makes the response easy to branch on programmatically.

### 3. Ask for a second opinion (advisory only)
```bash
bash "$SKILL_DIR/scripts/codex_session.sh" start --state-dir "$STATE" --sandbox read-only \
    orchestrator-choice "Here is my draft recommendation: <summary>. Red-team it — what am I missing, what would you choose instead, and why?"
```
Treat this as one input to your judgment, not a gate: agreement is weak evidence, disagreement is the useful signal. Don't block or auto-approve anything on the answer.

### 4. Scripted/CI automation
```bash
codex exec --json --sandbox workspace-write \
    "run the test suite, fix any failing tests, and summarize what changed" \
    | tee run.jsonl | jq -r 'select(.type=="item.completed" and .item.type=="agent_message") | .item.text'
```
In CI, prefer [`openai/codex-action`](https://github.com/openai/codex-action), so build scripts never see the API key.

---

## Configuration and troubleshooting

- Config lives in `~/.codex/config.toml`. `-c key=value` overrides it for one run, and the value is parsed as TOML, falling back to a raw string.
- Codex reads `AGENTS.md` (global `~/.codex/` plus project root to cwd). Share one with `CLAUDE.md` rather than duplicating it.
- `unexpected argument` after `resume` means an exec-level-only flag is in the wrong place (see Resuming).
- For anything else (full flags, MCP, permission profiles, `--oss`, CI), check `https://developers.openai.com/codex/cli/reference` or `rtk proxy codex <cmd> --help` rather than guessing.
