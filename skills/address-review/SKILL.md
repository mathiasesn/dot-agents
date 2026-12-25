---
name: address-review
description: Handles a new reviewer round on the author's own pull request by checking every unresolved thread and review-body item against the head code, fixing it or pushing back with proof, self-reviewing the fixes, posting all replies as one review and re-requesting review. Use when a PR has new review comments, a changes-requested review or unresolved threads to answer. Not for reviewing another author's PR (use /review-pr) and not for triaging local findings (use /triage-findings).
argument-hint: "<#PR | PR URL> (default: this branch's PR)"
disable-model-invocation: true
version: 1.1.0
metadata:
  author: mathias
  tags: [review, pr-comments, github]
---

# Address review

Never post, re-request or merge without a yes. Step 3.5 says when to push without one. `/orchestrate` and `/full-review` cannot be launched with the Skill tool; read `~/.claude/commands/orchestrate.md` and `~/.claude/skills/full-review/SKILL.md` and follow them in this thread.

## Purpose

Turns one round of review comments on the author's own PR into fixes, proof-backed push-backs and one reply review. It is the write-side counterpart to `/full-review` and `/triage-findings`: the only one in the review loop that pushes, posts and re-requests, and it posts and re-requests only after the user says yes.

## Prerequisites

- `gh` authenticated for the PR's repo, and the PR branch checked out in a worktree.
- `python3` for JSON payloads, the draft guard (`~/.claude/hooks/pr_post_guard.py`) and the review log.
- The files this skill follows: `~/.claude/commands/orchestrate.md` (steps 5 and 7), `~/.claude/skills/full-review/SKILL.md`, `~/.claude/skills/triage-findings/references/draft-mode.md` and `~/.claude/REVIEW.md`.

## 1. Gather

1. Resolve the PR (`$ARGUMENTS`, else `gh pr view --json number`). It must be the user's own PR; otherwise stop and suggest `/review-pr`.
2. Work in the PR branch's worktree; `git pull --ff-only`. Record `BASE` = `git rev-parse HEAD`.
3. Fetch every review thread with GraphQL (`reviewThreads(first:100){nodes{id isResolved isOutdated path line comments(first:50){nodes{databaseId author{login} authorAssociation body createdAt}}} pageInfo{hasNextPage endCursor}}`) plus review bodies and PR comments, with their `authorAssociation` too. Paginate while `pageInfo`'s `hasNextPage` is true: 100 threads and 50 comments are page sizes, not totals. Open threads where the last comment is not by the user are the work list, plus each bullet in a review body (`Findings outside the diff`, `Not inline`, `Follow-ups`, `Nits`): answer those in the round summary, keyed by reviewer. PR comments that ask the author a question join the list too. Refresh the context file's PR discussion section (`~/.claude/REVIEW.md`).

## 2. Decide

For each open thread, check it against the head code and decide: **fix**, **push back** (it's wrong, or out of scope — with the reason), or **ask** (a trade-off for the user). Every push-back that was later overturned claimed a case "can't happen". Such a push-back must cite proof: a schema or validator line, a bounded read-only query that returns 0 (prod only with the user's yes), or the `path:line` of every writer of the value, with the leftover case named in Merge danger. Without proof, it becomes **ask**. For "gone at the new head", show the thread's scenario passing at head (a test or a live run): rewritten code is not fixed code. A deferral to a follow-up names the ticket or PR. A push-back against a reviewer's measurement (a timing, a count, a repro) needs a measurement of your own: quoting the spec's rejected-alternatives list is not enough. Re-check the rejected option against their numbers first. Bot findings (Copilot, the review gate) are threads like any other: verify them; ignore quota and status messages. Items a reviewer labels nit, optional or follow-up default to a ticket or follow-up PR; say which in the reply. Take one into this PR only when it stays inside files already touched, adds no package or lib, and the user says yes to that item; your recommendation is always to defer, and a standing "take your recommendations" is not that yes. Once a reviewer has approved, an optional item that adds a guard, a gate or new behavior goes to a follow-up PR unless the user picks it: nobody reviews it otherwise. Before extracting a new shared lib to answer a duplication comment, say in the reply why the code isn't merged into one place instead. Group threads that share a root cause; fix the cause once. For each fix, write down the input classes the thread names (and the ones its suggested fix misses).

Show one table — thread, author, path:line, decision, one-line reason — and ask the user to confirm or change decisions in one AskUserQuestion batch for the **ask** items. Don't walk through them one by one.

## 3. Fix

1. Fix the **fix** threads as in `~/.claude/commands/orchestrate.md` step 5: implementers, each brief lists the threads it answers (resolved ones too, which must not regress) and their input classes. For a thread that reports a bug, the implementer first writes a test at a seam that reaches the real pattern and shows it red, then fixes and shows it green. A thread whose bug cannot be reproduced is not fixed blind: it goes back to the user as **ask**, with what was tried. Commit per group with the thread links in the message, and name the cause that held. When you build a reviewer's suggested fix, review it as your own code (its input classes, partial failure, re-run) before pushing; if you diverge from it, say why in the reply.
2. If the base must be merged in (conflicts, or a dependency landed), do it now, before the review, so the review covers the resolution. Never push a merge resolution that has not been reviewed and live-tested.
   Run `/full-review BASE..HEAD`. Auto-fix its verified critical/high/medium findings once more the same way; report the rest. Fixes made in review rounds are where the next round's comments come from, so don't skip this.
3. Run the repo's CI lint, typecheck and tests on everything changed since the PR base. For each test the description or a reply names as the guard for a fix, check that CI actually runs it; if it is skipped there, fix the workflow or write `runs locally only`.
4. Following `~/.claude/commands/orchestrate.md` step 7, check every claim in the PR description against the code at HEAD, not just the parts this round touched. Draft an update if anything is stale, including dry-run output re-run at HEAD. Edit the description only after the push it describes has succeeded. Check the stack line too: a body that still says `Stacked on #N` after #N merged is stale. After a base merge or rebase, re-run every count and refresh every SHA the body cites at HEAD, not only this round's.

5. Commit and push without asking when all of these hold; the user running this skill is the yes for it:
   - every **ask** item is answered, and steps 3.2 and 3.3 pass with no critical, high or medium finding open;
   - the branch is the PR's own head branch and a feature branch for this task: not the default branch, not a shared or release branch (`development`, `staging`, `prod`), not one that deploys on push. The push is a plain one (never forced), and every commit it adds belongs to this round or the reviewed base merge;
   - every person whose comment led to a change is an `OWNER`, `MEMBER` or `COLLABORATOR` (`authorAssociation`), and this round's own commits touch no CI workflow, script that CI runs (tests are fine), git or agent hook, or dependency file: a push runs those before anyone has read them;
   - the user typed the command here. A round started by `/address-loop` or `/pr-steward` ("Loop trigger" or "steward trigger" in the prompt, or a steward handoff) still asks: other people's comments started it;
   - nobody said to hold back ("don't push", "don't publish yet").

   Otherwise leave the commits local and add the push to step 4's question, with the reason. After a push, update a draft PR's description right away; for a PR that is ready for review, the update goes in step 4's question, because reviewers read it.

## 4. Reply

Draft one reply per thread following `~/.claude/AGENTS.md` (kind, specific, short): for fixes, what changed and the commit SHA; for push-backs, the reason, quoting the spec, ticket or repo rule it rests on when there is one. Replies and the round summary follow draft mode's plain style (`~/.claude/skills/triage-findings/references/draft-mode.md`): no review-pipeline terms (/full-review, reviewers, proven) and no em dashes; say which command ran on which input. Run `python3 ~/.claude/hooks/pr_post_guard.py --lint <file>` on each draft (add `--sha-check` for the description) and fix each hit. Show all drafts, the description update and the pushed SHA, then ask once, as one AskUserQuestion batch: whether to post (and push, if step 3.5 held it back), and whom to re-request as a multiple-choice question (`~/.claude/AGENTS.md`, Pull requests), e.g. the people who left threads without approving, the PR's code-owner teams, or nobody.

On yes:
1. `git push`, if step 3.5 held it back. Never post a reply that cites a commit the remote doesn't have.
2. Post all replies as **one** review: `addPullRequestReview(input:{pullRequestId, commitOID})` → for each, `addPullRequestReviewThreadReply(input:{pullRequestReviewId, pullRequestReviewThreadId, body})` → `submitPullRequestReview(input:{pullRequestReviewId, event:COMMENT, body: ROUND_SUMMARY})`. Build bodies with `json.dumps()` in `python3`, not shell quoting.
3. `gh api -X PATCH repos/{owner}/{repo}/pulls/<n> -F body=@<file> --jq .html_url` if the description changed. Not `gh pr edit`: older `gh` versions fail there on the retired Projects API.
   The review body (the `submitPullRequestReview` body) is a short round summary: `Done in this push` (one line per thread group, with SHAs) and `Not in this push` (each deferred or pushed-back item, with its ticket or reason), plus what was run.
4. Check `gh pr view <n> --json mergeable,statusCheckRollup`: if it is `CONFLICTING` or checks did not start, merge the base (step 3.2) before re-requesting. If this PR bumps a package or chart version, run `git fetch origin <base>` and compare it with `origin/<base>` again now: an equal version merges cleanly and releases nothing. Never re-request a reviewer whose review stands at `APPROVED` (a later `COMMENTED` thread reply leaves it standing), not even after a code commit that goes beyond their comments: name them in the final report with what changed beyond their comments, and I re-request them in the GitHub UI. `pr_post_guard.py` (C4) blocks the request. Never merge on the older approval. Request anyone else only if I picked them in the question above; don't ask again: `gh api -X POST repos/{owner}/{repo}/pulls/<n>/requested_reviewers -f 'reviewers[]=<login>'` or `-f 'team_reviewers[]=<team slug>'`.

**Moved or superseded PR.** Reply on each open thread of the old PR (fixed in `<SHA>` on the new one, or deferred with its ticket), list the carried-over threads and the Not done list in the new body, re-run the evidence at the new head ("not repeated here" is a NOT DONE row), and close the old PR.

Never resolve threads on the user's own PR; the reviewer does that. Log decisions to `~/.claude/review-log.jsonl` as `~/.claude/skills/triage-findings/SKILL.md` describes, with `"mode": "address"`.

## Examples

- `/address-review` on the current branch → resolves the branch's PR, treats two open threads and one review-body nit as the work list, shows the decision table, fixes and pushes, and after one yes posts three replies in one review, re-requests the reviewer who did not approve and suggests a re-request of the approver in the report.
- `/address-review 1234` → the same round for PR 1234.
- `/address-review https://github.com/owner/repo/pull/1234` → the same round from the URL.
- A thread claims a null bug the schema forbids → **push back** citing the validator `path:line`, and name the leftover case in the round summary without touching code.
- A review body's nit outside the touched files → **defer** to a ticket and say so in the round summary; take it into this PR only if it stays inside touched files and the user says yes to that item.

## Troubleshooting

| Symptom | Do |
| --- | --- |
| `gh` unauthenticated, or the API returns `403` | Stop and ask the user to run `gh auth login`; never post through another client. |
| `gh` missing, or GitHub unreachable | Stop and ask. Open the reply with the blocker, even when the checkout has other problems too: GitHub access is unavailable, what failed (`gh` not installed, or the error), and how to restore it (install `gh`, then `gh auth login`). If the user supplies a local copy of the discussion, prepare the round from it, mark each item as copied, and still check the live threads before posting. |
| The PR's author is not the user | Stop and suggest `/review-pr`. |
| Worktree dirty, or HEAD is not the PR branch | Stop and ask how to handle the changes; never stash, reset or switch branches on the user's behalf. |
| Push rejected (non-fast-forward) | `git fetch` and inspect; rebase or merge only with a yes, never force-push without one, and re-run the round's evidence at the new head. |
| Review created, then a reply call failed | Do not create the review again. If it is still pending, post the remaining replies into it; if it is submitted, reply on each remaining thread and report which writes already landed. |
| More than 100 threads or 50 comments on a thread | Follow `pageInfo` until `hasNextPage` is false; a first page is not the whole list. |

## Limitations

- One round per run, on the author's own PR; it never resolves threads (the reviewer does) and never merges.
- It needs GitHub write access, `gh` and the branch's worktree.
- The self-review in step 3.2 runs `/full-review`, so a round costs subagent tokens and time.
