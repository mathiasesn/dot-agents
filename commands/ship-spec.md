---
description: Build a change and review-fix it until no blocking findings remain, then draft the PR. Use when a task, an approved plan-task spec or a Jira key is ready to implement end to end.
argument-hint: "[task | spec path | Jira key]"
disable-model-invocation: true
---

# Ship spec

Run the whole "create a PR" flow from this thread. Ask the user only for decisions that are theirs; fix everything else automatically. Never push or open the PR without a yes. Make scratch dirs with `mktemp -d` and leave them; never `rm -rf`, not even in `/tmp`. Put this rule in every sub-agent brief.

`/orchestrate` and `/full-review` cannot be launched with the Skill tool (model invocation is disabled). Follow `~/.claude/skills/orchestrate/SKILL.md` and `~/.claude/skills/full-review/SKILL.md` in this thread, and read each when its step starts: the first now, the second at step 2.

## Prerequisites

- A git checkout with an `origin` remote and an authenticated `gh` (`gh auth status`).
- These files, which the steps follow: `~/.claude/skills/orchestrate/SKILL.md`, `~/.claude/skills/address-review/SKILL.md`, `~/.claude/skills/full-review/SKILL.md`, `~/.claude/skills/no-comments/SKILL.md`, `~/.claude/skills/triage-findings/SKILL.md`, `~/.claude/hooks/pr_post_guard.py`. If one is missing, stop and say which.

## 1. Build

Follow `orchestrate/SKILL.md` steps 1–4 with `$ARGUMENTS` as the task, then only **Complete the context file**, **Check for gaps yourself** and, on a PR round, **PR rounds** from step 5. Fix each gap and each undone thread as in step 5's **Fix**, then do step 6 (simplify). Skip every `code-review` run in step 5: round 1 below runs it on the same range and verifies what it finds. If there is no spec yet and the task is more than a few small edits, run the `plan-task` skill first and wait for the user to approve the spec. Record the baseline SHA as `BASE`.

## 2. Review-fix loop (at most 3 rounds)

Each round, with `FROM` = `BASE` in round 1, else the SHA before the previous round's fixes:

1. Run `/full-review FROM..HEAD` with the branch's context file from `orchestrate/SKILL.md` step 1, not a SHA-named one. From round 2, launch only the context, code-review, live and codex reviewers, plus security when the fixes touch auth, input parsing, queries, secrets, permissions, shell or subprocess calls, file paths, network exposure, outbound URL requests, HTML or Markdown rendering and escaping, deserialization, cryptography, dependencies, CI or Dockerfiles, or code that launches agents or scripts (when unsure, launch it), and write `ocr – (fix round)` (and `security – (fix round)`) in **Reviewers**; they count as skipped, not failed. These reviewers also get the earlier rounds' fixed findings as a list, and must check each fix holds for every input class the finding named and opened no new hole.
2. Sort the findings:
   - **Auto-fix:** main-list critical, high and medium findings (proven, re-run live, or CONFIRMED for non-behavioral kinds) with one clear fix that stays inside the intent. The fix must turn the finding's `run.sh` green.
   - **Ask:** anything that changes scope, behavior a user sees, a stated trade-off, or has more than one reasonable fix. Also a fix that adds a new mechanism (a race, a cache, a kill, a retry), and a completeness finding for tools or patterns the repo does not use.
   - **Reproduce first:** the Unverified section above low. Show each with the verifier's "what a human must run". Never auto-fix one, even when asked, until a command reproduces it failing (a red run).
   - **Defer:** low and nit. Collect them; don't fix them in the loop.
3. Ask about all **Ask** items in one AskUserQuestion batch (up to 4 per call), each with your recommendation first. Accepted ones join **Auto-fix**.
4. Fix all **Auto-fix** items as in `orchestrate/SKILL.md` step 5 (implementers, one commit per related group, fixes checked against each input class of their finding). Skip that step's `code-review` re-run after rounds 1 and 2, because the next round reviews the same commits; run it after round 3's fixes, which no later round covers, and report what it finds without fixing it. Reuse one shared root cause fix for findings that share one.
5. Stop after a round that found no auto-fix items or committed no fix, and report the open items; a round that committed a fix is always followed by the next one. After round 3, stop and report what is still blocking.

## 3. Finish

1. Show the deferred low/nit findings as one list and ask which to fix (default: none). Fix the chosen ones and commit them. Then read `~/.claude/skills/no-comments/SKILL.md` and follow it on `BASE..HEAD` (the Skill tool can't launch it), and commit its accepted deletions and fixes. Don't run `/simplify` again: step 1 ran it before the review, so its edits were reviewed too.
2. Run `orchestrate/SKILL.md` step 7 (CI commands, mutation checks, docs, live check, cleanup, PR description), but skip its `/full-review` run: the loop in step 2 already reviewed the change. Commit every fix step 7 makes. Just before its `git merge-tree` check (a merged base would widen the range), if anything since the start of step 3 changed code or tests (not only comments or docs), run `code-review` once with `high <SHA at the start of step 3>..HEAD`, as in `orchestrate/SKILL.md` step 5, but report what it finds without fixing it. In the description add a **Not done / follow-ups** list with the deferred findings, what the late `code-review` runs (this one and round 3's) found, and any deploy order (other PRs or deploys this needs first).
3. If **Merge danger** says one-way door, list what can't be undone above the question. List what the late `code-review` runs found there too. Run `python3 ~/.claude/hooks/pr_post_guard.py --lint <description file> --sha-check` and fix each hit. Show the description and ask: push and open a draft PR? On no, stop with the commits local and the description file path in the report. On yes: `git push -u origin HEAD`, then `gh pr create --draft --assignee @me --title "<literal>" --body-file <file>`, never through shell variables set in an earlier call. Add labels when the PR has none: pick from `gh label list` and post them with `gh api -X POST 'repos/{owner}/{repo}/issues/<n>/labels' -f 'labels[]=<name>'`, leaving `claude-review` and `human-review` alone. When the PR already exists, update its body with `gh pr edit --body-file` and leave its draft/ready state alone: never `gh pr ready --undo`. Open a stack only when every layer builds and passes CI at its own head (run it there first); otherwise it is one PR with per-commit notes. After the push, check `gh pr checks`; when they fail because the base moved, merge the base as in `orchestrate/SKILL.md` step 7 before anyone is asked to review. A moved or superseded PR follows `~/.claude/skills/address-review/SKILL.md` Step 4.
4. For a bug, re-run the red loop (the reproducer `orchestrate/SKILL.md` step 2 has the first subtask build) on the original, un-minimised scenario and include its output in **Evidence**.
5. Append every auto-fixed, asked and deferred finding, and what the late `code-review` runs found (as `deferred`), to `~/.claude/review-log.jsonl` as `triage-findings` describes, with `"mode": "ship"` (kept from the old `/ship` name so earlier entries count together).

End with orchestrate's output format, plus the rounds run and findings fixed per round.

## Examples

- `/ship-spec ~/code/my-app/specs/review-evidence.md`: builds the approved spec, runs review rounds, then shows the PR description and asks before pushing.
- `/ship-spec PROJ-123`: reads the Jira issue as the task; if it needs more than a few small edits and has no spec, runs `plan-task` first and waits for approval.
- `/ship-spec fix the CSV export dropping the last row`: a bug, so the first subtask builds a red loop; step 3.4 re-runs it on the original input for **Evidence**.

## Limitations

- At most 3 review rounds; whatever still blocks after round 3 is reported, not fixed.
- Never merges, and never pushes or opens the PR without a yes.
- Unverified findings are never auto-fixed until they have a red run.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `pr_post_guard.py --lint` prints hits | Fix each hit in the description file and run it again until it prints none. |
| `gh pr checks` fails because the base moved | Merge the base as in `orchestrate/SKILL.md` step 7, then re-check before asking for review. |
| Each round brings new findings in the same area | Stop after round 3 and report it; it usually needs a scope decision from the user, not another fix. |
