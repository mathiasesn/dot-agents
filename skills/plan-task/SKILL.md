---
name: plan-task
description: Interview the user to produce a clear, complete spec.md for a task before any implementation. Use when the user wants a spec or written plan before coding (a feature, bug fix or change), or says "spec this out", "write a spec", "plan this before coding", "interview me before coding".
version: 1.0.0
metadata:
  author: mathias
  tags: [planning, spec, interview]
---

# Plan Task

## Purpose

Produce a spec by interviewing the user. **Ask only what would change the spec**: asking
about a task that is already clear wastes the user's time and makes results worse. The loop
ends when `## Open questions` is empty and the user approves, either in words or by running
`/ship-spec`. Never implement anything inside this skill.

## Prerequisites

- A git repo for the task (the spec goes in its main checkout's `specs/`).
- `gh` authenticated, for linked PRs and open PRs on the same files.
- `~/.claude/TASK-CONTEXT.md` (how to fetch PR/Jira context) and
  `~/.claude/skills/show-me/SKILL.md` (visual formats for the approach).
- `/ship-spec` (`~/.claude/commands/ship-spec.md`) to approve and implement the spec.

## Workflow

1. **Explore first.** Read relevant code, configs, and docs to build context. Never ask
   the user something you can discover by reading the repo. Also read the existing
   `specs/*.md` in the main checkout for decisions already made. Collect the PR, issues and
   Jira tickets the user names (URL, `#123`, a Jira key), and the open PR and Jira key of the
   current branch, with their descriptions, comments and links, as described in
   `~/.claude/TASK-CONTEXT.md`, instead of asking the user to paste them. Put their URLs
   in the spec's Problem section, and never ask what they already answer. Read the parent epic's
   comments too, and `rg` the sibling apps for the same pattern before planning a new helper or
   lint rule. Any query
   against a production system must be read-only and bounded (limit, timeout). Note the
   files, functions and interfaces the change will touch. For a ticket that removes or renames
   a term, `rg -i` the term, not the ticket's sentence, across UI, emails and prompts, and list
   each hit under Files and interfaces as changed or kept. Summarize what you
   learned in one or two sentences before asking anything.

2. **Draft the spec** at `<main checkout>/specs/<slug>.md`, where the main checkout is
   `$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")` of the repo the
   task targets (run it in that repo, not a parent directory), so the spec survives when a
   worktree is removed. `<slug>` = kebab-case of the task title. If `specs/` is not
   gitignored (`git check-ignore -q specs/x.md`), create `specs/.gitignore` containing `*`.
   Never commit the spec. Fill every section you can from the request and your
   exploration. Mark each unknown inline with `[UNRESOLVED: ...]` and list it under
   `## Open questions`. Use the template below. Keep it short enough to review in one
   sitting, and write `none` under sections that don't apply.

3. **Detect gaps.** Scan the draft for anything underspecified: vague goals, undefined
   scope boundaries, untestable acceptance criteria, unstated constraints, unhandled edge
   cases. Each becomes an open question, unless it has an obvious default: record that
   under `## Defaults` instead of asking. Branch, PR, ticket and naming choices are never
   questions; `/ship-spec` handles delivery. If nothing open would change the spec, skip
   the interview and go to step 8.
   For each assumption about how existing code behaves for the records this task targets
   (which code path they take, windows, limits, join keys, what an error returns), cite the
   `path:line` that proves it, following the path *that cohort* takes (e.g. already-active
   vs new panelists). Any you cannot cite is an open question.
   Most human review findings on these PRs were about what a value *means*, not how the
   code is written. So for each status, error code, flag, metric or charge the change
   reads or writes, the spec states what every value means downstream (who retries, alerts,
   bills, hides or displays on it, e.g. what a 429 or `PERMANENT_ERROR` does to the job).
   For each user-facing number, the spec gives its exact label, unit and window. For
   metered features, it says which requests are charged, and what happens on retry, failure
   and cache miss. For UI, it says what shows while loading, on 4xx/5xx, at the rate limit,
   and on empty or null data. Anything you can't cite from code or the ticket is an open
   question.
   List the open PRs that touch the same files (`gh pr list --state open --json
   number,title,headRefName,files`). Each one is a merge-order item for `## Rollout`.
   Finding facts is your job, never the user's: when a question needs one (a prod count,
   how a caller behaves), dispatch an `Explore` subagent instead of asking, and ask the
   questions that don't depend on it meanwhile.
   When the approach rests on how an external API behaves, make one bounded, read-only real request for a known hit and one for a known miss (ask first if it is paid or mutating), and have the tests use trimmed, redacted copies of the recorded responses (no PII, tokens, signed URLs or auth headers), never hand-written ones.
   Measure the cost estimates an approach rests on (a download time, a query cost, a build time) instead of guessing (e.g. a 1–3 s estimate that measured 18–19 s in practice). For each alternative you reject under `## Defaults`, record the blocker and whether a small change would remove it.
   When the change touches workers or services that share a queue, DB or bucket with other versions or deployments, the Rollout says what happens while old and new run side by side (rolling update, host by host, rollback), and which other deployments read any default it changes.
   The Rollout also lists what a revert leaves behind (external settings, already-routed work, generated files), the restore order, and one observation that proves the old consumer can use it. A new manual prerequisite for a live service (a node label, a secret, DNS) goes in the incremental release steps, not only the one-time setup.
   For a job that fills or repairs a missing field, list every writer that creates rows without it, and record "fix the writer" as the approach or as a rejected alternative under `## Defaults`. A since-last-run cursor is stamped after success, never at claim.
   Propose the **test seams**: the public boundaries the acceptance tests go through. Prefer
   existing seams, the highest one that reaches the behavior, and as few as possible. Unless
   the choice is obvious, confirming them is an open question.

4. **Rank by impact.** Order open questions by how much the answer would change the spec
   times how unsure you are of it. Scope/approach forks rank above details.

5. **Ask.** Use AskUserQuestion.
   - If the request has several parts, or you would add parts the user did not ask for,
     first ask one multiSelect question about which parts are in scope.
   - Then ask in rounds. A round is the **frontier**: every open question whose answer does
     not depend on another open question. Ask the whole frontier at once (up to 4 per
     AskUserQuestion call, several calls if needed), highest impact first. A question that
     depends on an answer still pending waits for the next round.
   - When the user owns the answer (copy, wording, thresholds, designs), ask for free text
     instead of inventing options.
   - Otherwise put your recommended option first, labelled `(Recommended)`, with a one-line
     reason in its description.
   - Ask about expected behavior, edge cases and trade-offs. Never ask about implementation
     details the code answers or the user is unlikely to know.

6. **Fold in + report.** Update the spec with the answer (this may surface new questions
   or resolve several). Delete each answered item from `## Open questions`; a ticked item
   still counts as open. Then reflect the updated understanding in one or two sentences and
   report the count: `Open items remaining: N`.

7. **Loop** to step 4 until `## Open questions` is empty. After every 5 questions asked,
   if any remain, ask once whether to keep going or take your recommended answers for the
   rest. Taken answers move to `## Defaults`, marked `assumed`.

8. **Hand over.** Check that every path, function and command named in the spec exists
   (`rg`, `ls`); fix or turn into an open question anything that doesn't. Summarize the spec in a few lines (goals, approach, acceptance criteria,
   defaults taken), with the approach shown as the visual from `## Proposed approach` and end with: `Reply with changes, or run /ship-spec <absolute spec path>
   to approve, implement, review and draft the PR.` Anything the user raises becomes a new open question — return
   to step 4.

## Examples

- "Spec out rate limiting for the export endpoint" → explore the endpoint and its callers,
  draft `specs/export-rate-limit.md`, ask what a 429 means to clients and the limit value
  (user-owned, free text), record the obvious defaults, hand over.
- "Write a spec for fixing #412" → read the issue and its comments, cite the failing path,
  make the acceptance criterion a command that reproduces the reported error; if nothing is
  open, skip the interview and hand over.
- "Interview me before coding the usage chart on the billing page" → find the data source
  and component, then ask what shows while loading, on 4xx/5xx and on empty data, and the
  chart's exact label, unit and window.
- "Scope a backfill for invoices missing a tax code" → run a read-only, bounded prod count
  for the Rollout estimate, include the invoice IDs from the ticket, and make one acceptance
  criterion a dry run whose counts match it.
- Not this skill: "fix this typo", "implement the spec in specs/x.md" (that is `/ship-spec`),
  "explain how the exporter works".

## Limitations

- Produces a spec only; implementation, review and the PR belong to `/ship-spec`.
- Facts about production come only from read-only, bounded queries; if none are allowed,
  they stay open questions or `assumed` defaults.
- The spec is gitignored and never committed, so it lives only in the main checkout.

## Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| Spec vanished after a worktree was removed | Written inside the worktree | Write to the main checkout path from step 2 |
| `specs/` shows up in `git status` | Not gitignored | Create `specs/.gitignore` containing `*` |
| Too many questions | Asking what the code or defaults answer | Move it to `## Defaults` or dispatch `Explore` |
| Hand-over check fails on a path | Name invented or renamed | Fix it from `rg`, or make it an open question |
| `gh` errors with "not logged in" | `gh` unauthenticated | Ask the user to run `! gh auth login`; meanwhile list the PR context as an open question |
| `git rev-parse` fails | Not inside the task's repo | Ask which repo the task targets, then `cd` there before drafting |
| Jira ticket can't be fetched | No access or wrong key | Ask the user to paste the ticket text; keep its key in Problem / Why |
| User declines or can't answer | Answer unknown to them too | Take your recommended answer into `## Defaults`, marked `assumed`, and add it to `## Risks` |

## Spec template

```md
# <Task title>

## Problem / Why
What problem this solves and why it matters now.

## Goals
Concrete outcomes this task must achieve.

## Non-goals
Explicitly out of scope, to prevent scope creep.

## Constraints
Tech stack, compatibility, deadlines, dependencies, things that must not change.

## Rollout
Prerequisites (other PRs merged, workers deployed) and how the code refuses to run without
them. Open PRs on the same files, and the merge order. The ordered run steps, and which services must deploy together. For bulk or one-off
scripts: the expected number of affected records, found independently of the code (e.g. a
read-only prod count), and the dry-run command that must reproduce it. `none` if trivial.

## Proposed approach
The intended implementation strategy at a high level. Lead with the smallest visual that shows
the change, in one of the formats from `~/.claude/skills/show-me/SKILL.md`: a `diff` of the call tree, file tree or
component tree against today's code, or a text sequence diagram for a flow across services.

## Meaning of values
Each status, error code, metric, label and charge the change touches: what each value means
downstream, and the exact user-facing wording, unit and window. Loading, error, rate-limit
and empty states for UI. `none` if the change touches none.

## Files and interfaces
Paths, functions, endpoints and tables the change touches, found while exploring.

## Acceptance criteria
For a bug: one command, already run, that goes red on the reported symptom (the user's exact
error or wrong output, not a nearby failure); the fix makes it green.
Each criterion with the command or test that proves it and what it must show, e.g.
`uv run pytest tests/test_x.py::test_y` passes. A test still to be written counts; name it.
The last criterion is an end-to-end check through the real entry point.
For a backfill or repair, one criterion is a full dry run whose counts match the Rollout
estimate and include the records the bug report names; a dry run that finds 0 fails it.

## Test seams
Each seam the tests go through, with what it catches and what it misses. Expected values come
from the spec or a worked example, never recomputed the way the code computes them.

## Defaults
Decisions taken without asking, each with its reason. The user can override them.

## Open questions
- [ ] Each unresolved item. MUST be empty before hand-over.

## Risks
Known unknowns, things likely to go wrong, fallbacks.
```
