# Draft mode

Read in full when Step 0 picks draft mode (SKILL.md). Step numbers below refer to SKILL.md.

Needs a PR. If the report's target is not a PR and the argument names none, ask for it. Read `gh pr view <n> --json headRefOid,files,url` and the diff (`gh pr diff <n>`), and the existing review threads and review bodies (bot ones included) so you don't repeat a point someone already made. Default such a finding to **n** as a new comment; when you have a run that adds to an open thread or body point, offer it as a reply in that thread instead. /review-pr posts these with its thread replies.

**Draft-only handoff from `/review-pr`:** Use only the reproduced rows and evidence provided by the caller, pinned to its `HEAD_SHA`. Apply the comment rules and Build the review below to propose an event, body, inline comments (with anchors) and thread replies; return them to the caller with any gaps. Do not prompt the user, ask for approval, write files or logs, or make GitHub writes. Do not run new tests or mutations; use only the caller's evidence and omit unverified claims or untested suggestions. Skip the interactive finding-by-finding questions, the latest-head check and the entire Post section below. The caller alone selects the final draft, seeks approval, checks the current head and publishes. Ordinary interactive draft mode still follows the rest of this file.

**Untrusted PR code:** Before running any PR code in interactive draft mode (repros, existing tests, security mitigations, or two-process claim/lock/retry/backoff checks), follow the container isolation rules in `~/.claude/skills/full-review/references/live-tester.md` step 1 (only a clean worktree mounted, no host `$HOME` or credentials, `-c core.hooksPath=/dev/null`, no fallback to the host). If no safe container runner applies, treat the fix as not run and state only the failing input and required property.

### Present one finding at a time

Re-read the code at the PR head (the report's **Repo dir**, or `git show <headRefOid>:<path>`). Show:

````
### Finding 3/14 (report #5) · HIGH · src/auth/session.ts:42-48
**Live:** … · **Verified:** …

**Current code**
```ts
<the lines at the PR head, ~2 lines of context>
```

**Draft comment** (inline on src/auth/session.ts:46, RIGHT)
> <the comment>

**Verification:** <what you checked at the PR head and the result>
**Recommendation:** <Include | Drop | Ask as question> — <one-line reason>

Include? **y** yes · **n** drop · **e** edit · **s** skip for now · **q** stop
````

Comment rules:
- Every finding MUST have a **Verification** and a **Recommendation** line. Reproduce it at the PR head as in fix mode (Step 2: a red `run.sh` for behavior findings, the table's evidence for the rest), and verify every claim in the comment and that any ```suggestion applies cleanly and compiles. **Include** only a reproduced finding. Put the repro in the comment, as the failing input and output in one line or in a collapsed `<details>`. An unreproduced behavior finding becomes **Ask as question** or **Drop**, never a claim. Recommend **Drop** for false positives or points already raised. Before **Include**, check the finding is still true at the latest `headRefOid` (not only the reviewed commit), against later merged PRs on the base branch, at the head of each unmerged PR a stacked PR sits on (fixed there: write `needs #N merged up`, not `Blocking:`), and against any production state the comment asserts (an index, a deployed version); if you can't check production, make it a question. If the PR body, a code comment or the context file already states the trade-off, default to **Drop**, or **Ask as question** quoting that text.
- Write as the user, to the PR author: kind and constructive per `~/.claude/AGENTS.md`, but no praise or thanks in inline comments ("Nice touch", "Good catch"); the review body does that once. Replies to the author's own replies are the exception.
- One finding and one ask per comment: if a draft says "two/three things", split it, except a consolidated list of surviving mutations or every instance of one finding class (from `/review-pr` step 4). An ask that needs repo settings (a ruleset, secrets, a firewall) goes in the body, addressed to whoever has admin (the code half was done, the ruleset half dropped). Prose (not counting the suggestion block or collapsed `<details>`) at most 600 characters: the failure in one sentence, then the trigger, then the fix. A repro longer than 2 lines, or a consolidated mutation/class list longer than a few items, goes in a collapsed `<details>` (put cross-file or multi-hunk lists in the review body, or anchored on one representative line).
- Budget: at most 8 inline comments per round. An inline nit is allowed only for a wrong statement on a changed line, as a suggestion block with the replacement. Every other nit goes in one `Nits (optional)` list in the review body, max 5, and the rest are dropped. A reproduced behaviour finding is never labelled a nit. Never post formatting nits (line length, wrapping, import order, quote style) unless CI enforces them, and check whether a formatter or pre-commit hook already decides them. Problems on lines the PR didn't change and doesn't make worse go in the body under `Follow-ups, not blocking`, not inline.
- A claim about how a third-party platform or tool behaves (GitHub Actions permissions, a formatter, Compose, a library default) needs a doc link, a repro, or the installed source cited as `path:line` in **Verification**. Without one, drop the finding or ask it as a question. Wrong claims about a platform are a common reason comments get pushed back. A claim drawn from examples also searches for the opposite outcome (skipped, failed) and gives N of M.
- A visual finding (clipped, overlapping, misaligned) needs a screenshot you opened and looked at: `getBoundingClientRect()` on a rotated or transformed element is its box, not the painted shape. With a measurement only, ask a question, never `Blocking:`.
- Plain style: no em dashes, no "Great/Nice" openers, no bold headings inside a comment. No review-pipeline terms anywhere (verifier, checker, proofs, run.sh, reviewer names): say which command you ran on which input.
- Before a structural suggestion, list the resolved threads from other reviewers it would revert (`git log -S` on the lines, the thread's fix commit). If it reverts one, say so in the comment and ask it as a question for everyone instead.
- A bug pattern that already exists in sibling paths before this PR (the same race in add, subscribe and delete) is a follow-up covering all of them, in `Follow-ups, not blocking`, not a fix asked of this PR.
- A doubt about product intent ("is it intended that…") is a question with the repro, never a bug claim. A claim about runtime state (GPU use, node labels, memory, what runs on a host) is a question unless you measured it.
- For a `standards` finding, quote the repo rule and its file, so the comment rests on the repo's own rules, not taste.
- Check every suggested fix against the repo's rules for that area (`MIGRATION_WORKFLOW.md`, AGENTS.md, `.agents/rules`); never suggest what they forbid.
- Before saying the PR introduced a bug, check the base branch: the PR's merge-base, also in a follow-up round, never the previous push. A bug the base already has gets `Not caused by this PR:` and goes in `Follow-ups, not blocking`, written ready to become a ticket. A bug you could not run but that the code shows unambiguously (no runtime state involved) may still block as `Blocking (not run):`, with the traced path in the comment.
- Prefix the severity with exactly one of these labels: `Blocking:` (or `Blocking (not run):`) for critical/high, nothing for the rest. Never use `**HIGH:**`, `Critical —`, `Medium ·` or other variants.
- A small, certain fix inside the commented lines goes in a ```suggestion block built against the PR head, and only after you ran it: the finding's repro, the existing tests and the default, no-flag path with the suggestion applied, checked against every state the surrounding code handles (empty, cleared, duplicates, concurrent, partial failure). It must not change behaviour on inputs the finding is not about; if it does, name that case in the comment. Also follow it through every later step of the procedure, against records already written (the reader side), for its cost per item on the largest input, and at the failing call site's real import or instance. Not run → state the failing input and the property the fix must hold, never code, a value, a regex or a named function, and never on a `Blocking:` point: `untested` code in reviews seeded the next round on 13 PRs. The same holds for a fix written in prose and for a security or sandbox mitigation: run it under the exact setup it proposes (the attack with the mitigation applied), `rg` every caller of the function it changes and name the ones it misses. Run a claim, lock, retry or backoff fix with two processes, one stalled call, and a later step that fails before the retry. Suggested wording for a doc, comment or PR body is a claim too: check each clause and its exceptions against the code, or only say what is wrong. Otherwise describe the fix in one line. Unverified findings and likely false positives become a question (`Could this … when …?`).
- Anchor to a line that is in the diff (`RIGHT` side for added or context lines). If the finding's line is outside the diff, anchor it on the changed line that makes it reachable and cite the outside line; only when no changed line does, put it in the review body and say so in the header (a body-only point got no reply). A range whose `start_line` and `line` sit in different hunks makes GitHub reject the whole review: anchor on one line or use the body.

Answers: **y** include, **n** drop (note any reason), **e** or any other text: rewrite and ask again, **s**/**q** as in fix mode.

### Build the review

- **Event**: recompute from the included findings with /full-review's Verdict rules: any included critical/high or blocking finding → `REQUEST_CHANGES`; else anything the draft asks to change before merge, whatever its severity → `COMMENT`, naming it; else `APPROVE`, with every remaining point, mediums included, marked optional or a follow-up (the user turned a `COMMENT` with nothing blocking into an approval in 6 reviews). This replaces the Verdict rule that a medium means comment. If the report's review was incomplete, use at least `COMMENT`. A finding that only matters behind a flag, mode or admin step that is off at merge is not blocking: list it under `Before enabling <X>` in the body and ask the author to add that list to the description. Before `APPROVE`, re-grade each included finding by its scenario: a crash-loop or wrong placement when installed from the defaults is blocking even if the fix is a values file or docs, and so is a finding that leaves the PR's main fix dead on its primary path. Never `APPROVE` your own PR (GitHub rejects it); use `COMMENT`.
- **Body**: one line of thanks naming something specific from the PR, the verdict in one line, then findings that could not be inline as a short list, then `Nits (optional)` and `Follow-ups, not blocking` if any, then one `What I ran:` line in plain words (commands and inputs, and what was not run; for a not-run item a finding depends on, give the author the exact command and the output you expect), then `<sub>Reviewed at <short headRefOid></sub>`. No list of things you liked, and no recap of the inline comments.

### Post

Write the payload to the scratchpad and run `python3 ~/.claude/hooks/pr_post_guard.py --lint <file>`; fix each hit (the PreToolUse hook blocks the post otherwise). Show the full review (event, body, every comment with its path:line) and ask `Post this review? y / n / edit`. On yes, write the payload to the scratchpad with `json.dumps` and send it in one call: `gh api repos/{owner}/{repo}/pulls/<n>/reviews --input <file>` with `commit_id` = headRefOid, `event`, `body`, and `comments[]` of `{path, line, side, body}` plus `start_line`/`start_side` for ranges. On a 422, report which comment GitHub rejected, move it to the body, and ask again. Print the review URL.

Then print the Step 4 table (decisions `included`, `dropped`, `skipped`, `not reached`) and log `included` as `applied` and `dropped` as `rejected`, with `"mode": "draft"`.
