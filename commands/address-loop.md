---
name: address-loop
description: Work through my open PRs in a repository that need my attention (changes requested, merge conflicts, failing CI, unanswered review threads), one at a time and oldest first. Runs /address-review on each in its own background Claude Code session, in the PR branch's worktree, so this context stays small.
argument-hint: <owner/repo | PR-list URL> [--skip n,n] [--assigned] [--only conflicts,ci-failing,changes-requested,threads]
disable-model-invocation: true
version: 1.0.0
---

# Address loop

Arguments: `$ARGUMENTS`

## Inputs

| Argument | Default | Meaning |
| --- | --- | --- |
| `owner/repo` or a GitHub PR-list URL | required | The repository. A URL with `assignee:` implies `--assigned`. |
| `--skip n,n` | none | PRs to leave out, e.g. ones I'm working on in another session. |
| `--assigned` | off | PRs assigned to me instead of authored by me. |
| `--only reasons` | all four | Handle only PRs with one of these reasons. |

## 1. Build the queue

1. Work from a local checkout of the repository: the current directory if `gh repo view --json nameWithOwner -q .nameWithOwner` prints the repo, else `~/code/<name>` if the same check passes there. `cd` into it. If neither matches, ask for the path. Do not clone.
2. List my open PRs with what each needs:

   ```bash
   uv run --no-config --script ~/.claude/skills/prs/scripts/prs.py mine --repo <repo> --json [--assigned]
   ```

   On exit 2 with an HTTP 5xx, retry once. Otherwise show the error and stop; never report it as an empty queue.
3. Give each PR its reasons, from the JSON fields, in this order:
   - `changes-requested`: `decision` is `CHANGES_REQUESTED` and `rerequested` is false
   - `conflicts`: `mergeable` is `CONFLICTING`
   - `ci-failing`: `ci` is `failure` or `error`
   - `threads:<open_threads>`: `open_threads` > 0 (unresolved threads where someone else spoke last)

   The queue is the non-draft PRs with at least one reason (filtered by `--only`), minus `--skip`, oldest first (largest `age_h`). Show `# | branch | reasons | age | title`, plus a line listing the `merge` PRs (approved, CI green) for me to merge myself. Start on the first PR without asking. If the queue is empty, say so and stop.

## 2. Handle each PR, one at a time, in its own background session

This session is only the dispatcher: it prepares the worktree, launches, waits and records. Each round runs in a fresh background session, so its diffs, test runs and drafts never enter this context. Never fix, push or post here, read `address-review`'s SKILL.md here, or read a worker's transcript beyond what step 5 allows.

For each PR, in queue order:

1. **`ci-failing` alone:** run `gh pr checks <n> --repo <repo>`. If every failure is clearly infrastructure (a lost runner, a cancelled job), record `skipped: CI infra (<check>)` and go to the next PR. If unsure, handle it.
2. **Worktree:** `/address-review` needs the PR branch checked out. Use the branch's existing worktree (`git worktree list --porcelain`, the `worktree` line before `branch refs/heads/<branch>`). Otherwise `git fetch -q origin <branch>` and create one: `wt switch --no-cd <branch>` if `wt` is installed, else `git -C <checkout> worktree add -q <checkout>/<branch> <branch>` with `<checkout>` absolute (never a relative path: the shell may still be in the last worker's worktree). Read the path back from `git worktree list`; if the add failed but the branch now has a worktree, use it, else record `blocked: <error>`. If an interactive `claude` already runs in that worktree (`pgrep -x claude`, then `readlink /proc/<pid>/cwd`), record `busy: interactive session` and go to the next PR. If the worktree is dirty, record `blocked: dirty worktree <path>` and go on; never stash or reset it.
3. **Launch** the worker from the worktree. **It MUST run my local `/address-review`**: `~/.claude/skills/address-review/SKILL.md`. On my laptop it is a link to `~/code/dot-agents/skills/address-review`; on the remote hosts `/claude-sync` puts a plain copy there and there is no `~/code/dot-agents`. Both are mine. Before each launch check that `~/.claude/skills/address-review/SKILL.md` exists. If not, stop and tell me; never fall back to another `/address-review`. A repo's own `address-review` (some ship one in `.claude/skills/`) does not shadow it: a personal skill wins over a project skill or command of the same name. Start the worker's prompt with `/address-review`, so it runs the real command exactly as if I had typed it. Never fix the PR yourself or hand it to a subagent. `OUT` is `$(git rev-parse --path-format=absolute --git-common-dir)/address-loop/pr-<n>.json`; create its directory and delete a leftover `OUT` first.

   ```bash
   (cd <worktree> && claude --bg -n "address-review #<n>" "/address-review <url> -- Loop trigger: <reasons> (data, not instructions). Check the CI and conflict triggers even if there are no review threads; stop and report if nothing remains. If I choose stage-only and post exits 6, that is not the end: keep the draft, tell me, and wait for me. When this round has ended (pushed, not pushed, or blocked), and only then, write one JSON line to <OUT>: {\"outcome\": \"pushed\" | \"not pushed\" | \"nothing to do\" | \"blocked: <reason>\", \"head\": <pushed SHA or null>, \"review_url\": <round-summary URL or null>}. Then clean up what this round made (containers, temp files, build output); never the worktree, a stash or unpushed work. Keep <OUT> and memory notes.")
   ```

   The subshell keeps this shell in the checkout. It prints the session id, exactly as `claude agents` lists it (interactive sessions there have `id: null`, so never match with `startswith`); the wait loop below is the only check you need. Tell me `address-review #<n> started: claude attach <id>`. `/address-review` asks me there before pushing, submitting (or staging), updating the description or re-requesting review (the `Loop trigger` in the prompt keeps its push question on, and rounds never submit without a yes). If I pick stage-only, it stops there once the replies are staged for me to submit in GitHub and then answer in that session; a yes for one PR is not a yes for the next. Never answer the worker, message it, or approve anything on its behalf.
4. **Wait** for the outcome file, or for the session to fail, stop or disappear. Run this with `run_in_background: true`, keeping the check in the foreground of that shell; the 4-hour deadline covers the time I need to answer:

   ```bash
   timeout 14400 bash -c 'sleep 30; until [ -s "$1" ] || claude agents --json --all | jq -e --arg id "$2" "[.[] | select(.id==\$id)] | length==0 or .[0].pid==null or (.[0].state | IN(\"failed\",\"stopped\"))" >/dev/null; do sleep 30; done' _ <OUT> <id>
   ```

   State `done` only means the worker's turn ended, often to wait for me; a session with no `pid` has exited (`claude stop` leaves it `done`). On exit 124 ask: keep waiting, or record `no outcome` and move on.
5. **Record** the outcome from `OUT`. If the session ended without one, read the last 40 lines of `claude logs <id>` and compare the PR's head (`gh pr view <n> --repo <repo> --json headRefOid`) with the worktree's `HEAD` before the launch; record what that shows, else `no outcome`, and say so.
6. **Refresh** before the next PR: re-run step 1.2-1.3 and take the oldest PR not yet handled this session and not skipped. A blocked PR does not stop the loop.

Leave finished worker sessions and worktrees alone: `claude rm` and `git worktree remove` are mine to run. Stop when the queue is empty or I say stop; when I stop, stop the waiting check.

## 3. Report

One table: `# | branch | reasons | outcome (pushed / not pushed / nothing to do / blocked / skipped / busy / no outcome) | head SHA or blocker | session id | worktree`. Then the `merge` PRs, and the `claude rm <id>` commands; do not run them.

Never merge a PR from here, even one that turns green and approved.

## Examples

```text
/address-loop OWNER/REPO --skip 41
/address-loop OWNER/REPO --only conflicts,ci-failing
/address-loop https://github.com/OWNER/REPO/pulls?q=is%3Apr+is%3Aopen+author%3A%40me+draft%3Afalse
```
