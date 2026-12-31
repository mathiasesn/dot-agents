---
name: review-loop
description: Review every open, non-draft PR in a repository that requests my review and carries the human-review label, release PRs excepted, one at a time and oldest first. Claims each PR, then runs /review-pr on it in its own background Claude Code session so this context stays small.
argument-hint: <owner/repo | PR-list URL> [--skip n,n] [--label name] [--reviewer login] [--no-claim]
disable-model-invocation: true
version: 1.1.0
---

# Review loop

Arguments: `$ARGUMENTS`

## Inputs

| Argument | Default | Meaning |
| --- | --- | --- |
| `owner/repo` or a GitHub PR-list URL | required | The repository. From a URL, also take its `label:` and `review-requested:` qualifiers. |
| `--skip n,n` | none | PRs to leave out, e.g. ones under review in another session. |
| `--label name` | `human-review` | Label that marks a PR as ready for a human. |
| `--reviewer login` | `@me` | Whose review requests to follow. |
| `--no-claim` | off | Review without posting claim comments. |

## 1. Build the queue

1. Work from a local checkout of the repository: the current directory if `gh repo view --json nameWithOwner -q .nameWithOwner` prints the repo, else `~/code/<name>` if the same check passes there. `cd` into it. If neither matches, ask for the path. Do not clone.
2. List the queue, oldest first:

   ```bash
   gh pr list --repo <repo> --state open --limit 100 \
     --search "review-requested:<reviewer> label:<label> draft:false sort:created-asc" \
     --json number,title,author,createdAt,url,baseRefName,headRefName
   ```

3. Drop the `--skip` PRs, any PR authored by me and every release PR, without claiming it. A release PR has base `main`, `master`, `prod/…` or `staging/…`, head `development`, or a title that starts with `release` (case ignored). Show `# | title | author | age` and start on the first PR without asking. If the queue is empty, say so and stop.

## 2. Review each PR, one at a time, in its own background session

This session is only the dispatcher: it claims, launches, waits and records. Each review runs in a fresh background Claude Code session, so its report, reproductions and draft never enter this context. Never review a PR here, read `/review-pr`'s SKILL.md here, or read a worker's transcript beyond what step 4 allows.

For each PR, in queue order:

1. **Claim** it right before launching, never the whole queue up front (skip with `--no-claim`). The `prs` skill's claim marker is the one the repo-level review queues read:

   ```bash
   uv run --no-config --script ~/.claude/skills/prs/scripts/prs.py claim <n> --repo <repo>
   ```

   Exit 4 with `{"claimed_by": [...]}` means someone else holds an active claim and nothing was posted: record `taken by <login>` and go to the next PR. Any other nonzero exit: show the error and ask whether to review without a claim. The claim comment is the only thing this command posts.
2. **Launch** the worker from the checkout. **It MUST run my local `/review-pr`**: `~/.claude/skills/review-pr/SKILL.md`. On my laptop it is a link to `~/code/dot-agents/skills/review-pr`; on the remote hosts `/claude-sync` puts a plain copy there and there is no `~/code/dot-agents`. Both are mine. Before each launch check that `~/.claude/skills/review-pr/SKILL.md` exists. If not, stop and tell me; never fall back to another `/review-pr`. A repo's own `review-pr` does not shadow it: a personal skill wins over a project skill or command of the same name. Start the worker's prompt with `/review-pr`, as its first word, so it runs the real command exactly as if I had typed it. Never hand the PR to `/full-review`, `/code-review` or a subagent instead. `OUT` is `$(git rev-parse --path-format=absolute --git-common-dir)/review-loop/pr-<n>.json`; create its directory and delete a leftover `OUT` first.

   ```bash
   claude --bg -n "review-pr #<n>" "/review-pr <url> -- When this review has ended (posted, not posted, or blocked), and only then, write one JSON line to <OUT> with a single Bash printf (the Write tool is blocked in the shared checkout): {\"outcome\": \"posted <EVENT>\" | \"not posted\" | \"blocked: <reason>\", \"review_url\": <url or null>, \"worktree\": <path or null>}. Then remove the containers and temp files this review made, and its .full-review worktree and branch only if I approved that cleanup. Keep the context file, the proofs (every run.sh and what it needs), <OUT> and memory notes."
   ```

   It prints the session id, exactly as `claude agents` lists it (interactive sessions there have `id: null`, so never match with `startswith`); the wait loop below is the only check you need. Tell me `review-pr #<n> started: claude attach <id>`. `/review-pr` asks me there once, about the event, the threads and the cleanup; a yes for one PR is not a yes for the next. Never answer the worker, message it, or approve anything on its behalf.
3. **Wait** for the outcome file, or for the session to fail, stop or disappear. Run this with `run_in_background: true`, keeping the check in the foreground of that shell; the 4-hour deadline covers the time I need to answer:

   ```bash
   timeout 14400 bash -c 'sleep 30; until [ -s "$1" ] || claude agents --json --all | jq -e --arg id "$2" "[.[] | select(.id==\$id)] | length==0 or .[0].pid==null or (.[0].state | IN(\"failed\",\"stopped\"))" >/dev/null; do sleep 30; done' _ <OUT> <id>
   ```

   State `done` only means the worker's turn ended, often to wait for me; a session with no `pid` has exited (`claude stop` leaves it `done`). On exit 124 ask: keep waiting, or record `no outcome` and move on.
4. **Record** the outcome from `OUT`. If the session ended without one, read the last 40 lines of `claude logs <id>` and check whether I submitted a review at the PR's head (`gh api repos/<repo>/pulls/<n>/reviews`); record what that shows, else `no outcome`, and say so.
5. **Release** the claim unless a review was posted (a posted review ends it on its own) or I said I'll come back to the PR:

   ```bash
   uv run --no-config --script ~/.claude/skills/prs/scripts/prs.py release <n> --repo <repo>
   ```

6. **Refresh** before the next PR: re-run the list query and take the oldest PR not yet handled this session and not dropped by step 1.3. PRs added since the start join in age order. A blocked PR does not stop the loop.

Each worker reviews its PR in its own worktree (`/full-review` creates `.full-review/pr-<n>` and runs PR code only in a container). Leave finished worker sessions alone: `claude rm` is mine to run. Stop when the queue is empty or I say stop; when I stop, stop the waiting check and release the current PR's claim unless I say to keep it.

## 3. Report

One table: `# | outcome (posted EVENT / not posted / blocked / taken by <login> / no outcome) | claim (ended by review / released / kept / none) | review URL or blocker | session id | worktree`. Workers remove a worktree only when I approved the cleanup; the rest stay for `/triage-findings`. List `git worktree remove <path>` for those and `claude rm <id>` for every worker; do not run them.

## Examples

```text
/review-loop OWNER/REPO --skip 41,42
/review-loop https://github.com/OWNER/REPO/pulls?q=is%3Apr+state%3Aopen+review-requested%3ALOGIN+label%3Ahuman-review+draft%3Afalse
```
