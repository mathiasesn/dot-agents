---
name: plan-task
description: Interview the user to produce a clear, complete spec.md for a task before any implementation. Use when the user wants a spec or written plan before coding (a feature, bug fix or change), or says "spec this out", "write a spec", "plan this before coding", "interview me before coding".
version: 2.0.0
metadata:
  author: mathias
  tags: [planning, spec, interview]
---

# Plan Task

## Purpose

Produce a spec by interviewing the user. **Ask only what would change the spec**: asking about a
task that is already clear wastes the user's time and makes results worse. The loop ends when
`## Open questions` is empty and the user approves, in words or by running `/ship-spec`. Never
implement anything inside this skill.

**Every turn re-reads the whole conversation, so turns are the cost.** Send everything that doesn't
depend on an earlier result together: several tool calls in one turn, several reads in one command.
A typical spec takes 10–15 turns.

## Prerequisites

- A git repo for the task, `python3` 3.11 or newer, and `gh` 2.88 or newer, logged in (for linked PRs and open PRs on the same files).
- `~/.claude/TASK-CONTEXT.md`: what counts as task context, and how to read Jira and Confluence.
- `/ship-spec` (`~/.claude/commands/ship-spec.md`), which implements the approved spec.

## Workflow

### 1. Gather, in one turn

Run this in the repo the task targets, naming every GitHub PR and issue in the request:

```bash
python3 -I <this skill's dir>/scripts/plan.py gather <scratchpad>/plan-<slug> '#123'
```

Run it as written: `uv run` would load `uv.toml` and `.venv` from the repo, which can be someone else's files.
You don't need to read the script. It asks origin for the base, and prints the base branch and SHA, the specs directory, existing specs, and
the branch's and the named PRs and issues with their comments and threads. In the same turn, read
`~/.claude/TASK-CONTEXT.md` (its "Use them" section applies to everything you fetch), fetch
each Jira ticket the user named (`getJiraIssue`, `view: "full"`), and start the first code searches.
Next turn, fetch what the branch name and the text link and the task needs: Jira tickets, Confluence pages
(`getConfluenceContent`), and GitHub issues (`gh issue view <n> --json title,body,comments`). For a PR that the task
continues or fixes, run `gh pr checks <url>`. Read the parent
epic's comments, the linked tickets the task depends on, and the existing specs that cover the same area.

End the command with `--base <branch>` when the work starts somewhere else: a stacked PR, a hotfix on a deploy
branch, or a task that continues the current branch or its open PR. Read code at the base, by the SHA `gather` prints,
not from disk: `git grep -n --full-name -e <pattern> <sha> -- :/`, `git show <sha>:<path>`. The checkout and its `origin/main` can be different.

### 2. Explore until each claim has a citation

- Never ask the user something you can find. When a question needs a fact (a production count, how a
  caller behaves), find it. Production queries are read-only and bounded (limit, timeout).
- Aim for five turns or fewer: list what you still need to know, then fetch all of it at once. Read
  whole functions, so you don't come back for the next 40 lines.
- When the answer means sweeping many files, or this conversation is already long, send an
  `Explore` subagent with the exact questions, the SHA and those two commands, and ask for `path:line` answers. Keep working meanwhile.
- For each assumption about how existing code behaves for the records this task targets (code path,
  window, limit, join key, what an error returns), note the `path:line` that proves it, following the
  path *those* records take to its end, e.g. what the user finally sees. What you can't cite is an
  open question.
- Before you change or remove a guard, limit, approval or workaround, find the commit or PR that added
  it (`git log -S<text> <SHA>`), and say in the spec what still covers that reason.
- For a bug, run the command that reproduces the reported symptom, and observe it where the user does (the
  rendered page, the HTTP response, the sent message), not in the state behind it. Use the real framework
  and libraries: a stand-in for the part that carries the symptom hides the bugs in it. In the spec, say
  what the reproduction still stubs and what that could hide.
- When a measurement surprises you (everything missing since one date, a count of 0, all rows alike),
  suspect the source or your query first. Confirm it by an independent route: another endpoint, the public
  site, the raw rows. If you can't, it is an open question, and the approach treats it as unknown: never
  recommend a default that silences an alert or drops records because of it.
- Before you settle on an approach, check it against every place the symptom shows and every way to reach it
  (first load, navigation, switching account, a slow response arriving last).
- Look in sibling apps for the same pattern before planning a new helper or lint rule.

Then apply every row that matches the change:

| The change | The spec must also say |
| --- | --- |
| reads or writes a status, error code, flag, metric or charge | what each value means downstream: who retries, alerts, bills, hides or shows on it |
| shows a number to users | its exact label, unit and window |
| touches a metered feature | which requests are charged, and what happens on retry, failure and cache miss |
| touches UI | what shows while loading, on 4xx/5xx, at the rate limit, and on empty or null data |
| removes or renames a term | every hit of `git grep -n -i --full-name -e <term> <SHA> -- :/` on the term itself, in UI, emails and prompts too, as changed or kept |
| relies on an external API | what one real read-only request for a known hit and one for a known miss returned (ask first if paid or mutating); tests use trimmed, redacted copies of those responses (no PII, tokens, signed URLs or auth headers), never hand-written ones |
| rests on a cost estimate (download, query, build) | the measured value, not a guess |
| touches a service that shares a queue, DB or bucket | what happens while old and new run side by side, and which other deployments read any default it changes |
| needs something new on a live service (secret, label, DNS) | that prerequisite in the release steps, not only in one-time setup |
| leaves something behind on revert (settings, routed work, files) | what stays, the restore order, and one observation that proves the old version can use it |
| fills or repairs a missing field | every writer that creates rows without it, with "fix the writer" as the approach or a rejected alternative; the affected count, found independently of the code; a since-last-run cursor is stamped after success, never at claim |

### 3. Write the spec

Write it once, complete, to `<specs dir>/<slug>.md` from the template below; `<slug>` is the task title
in kebab-case. If writing there is blocked, use the same folder in the current checkout (`specs/`, or
`specs/plan-task/` if `gather` printed that) with a `.gitignore` containing `*` in that folder, and say so
at hand-over. Never commit the spec.

- It must stand alone: the reader may be a new session on another machine. Use repo-relative paths
  (`../other-app/src/x.py:3` for a sibling repo), and copy in any fact that lives only in this conversation or the scratchpad.
- Write every citation in backticks, as `path:line` or `path:start-end`, with the full path from the root of
  the repository and one citation per line number: `app/x.py:3` and `app/x.py:9`, never `x.py:3,9`. The check
  reads no other form. Cite a file that is not in git, such as a dependency, without backticks.
- Name every file the change touches by its full path, in backticks, under `## Files and interfaces`, and a
  folder as `folder/`: the check looks there for the files of the open PRs. Write
  each file out: a pattern (`tests/test_*.py`) counts as its whole folder, and `**/x.py` as nothing.
- Keep it short enough to review in one sitting: roughly 4,000 characters for a small change, 10,000 for
  a large one. That is a guide for the first draft; never spend turns trimming to it. Leave out sections
  that don't apply, except the ones marked required.
- Mark each unknown inline with `[UNRESOLVED: ...]` and list it under `## Open questions`. If it has an
  obvious default, take it and record it under `## Defaults` instead. Branch, PR, ticket and naming
  choices are never questions; `/ship-spec` handles delivery.

If nothing open would change the spec, skip to step 5.

### 4. Ask

Use AskUserQuestion. Ask every question whose answer doesn't depend on another open one at once (up to
4 per call, several calls in one turn if needed), the ones that change the spec most first. Scope and
approach forks come before details. A question that depends on a pending answer waits for the next round.

- If the request has several parts, or you would add parts the user did not ask for, make the first
  question a multiSelect about which parts are in scope.
- At most 4 options per question. Put your recommendation first, labelled `(Recommended)`, with a
  one-line reason.
- Put the facts the user needs to decide in the question: they have not read the code.
- When running something can answer it (a layout, a timing, which approach works), first try two or three
  throwaway variants in the scratchpad, never in the repo. Record what that settles under `## Defaults`; for
  a matter of taste, ask with the screenshots.
- When the user owns the answer (copy, wording, thresholds, designs), ask for free text.
- Ask about expected behavior, edge cases, trade-offs and unclear test seams, never about details the
  code answers.
- If the user can't answer, or wants to stop, take your recommendation into `## Defaults`, marked
  `assumed`, and add it to `## Risks`. After 5 questions, ask once whether to do that for the rest.

Fold all answers in with one edit command, and remove the answered questions. If that opens new ones,
ask again, and say how many are left.

### 5. Check and hand over

```bash
python3 -I <this skill's dir>/scripts/plan.py check <spec path> --base <SHA>
```

`<SHA>` is the one `gather` printed, so the spec is checked against the code you read. Then, in one edit:

- fix everything under `FIX`;
- compare each cited line with what the spec claims about it, and correct the claim or the citation;
- under `NOT CHECKED`, rewrite what cites a file here in the form of step 3, and open the other citations yourself;
- open the PRs under `PARTLY READ`;
- confirm that what the spec says exists is real: files with `git ls-tree -r --name-only --full-tree <SHA> <path> <path>`, which
  leaves out a path that is not there, and functions, commands and flags with one
  `git grep -n --full-name -e <pattern> <SHA> -- :/`;
- put open PRs that really overlap in `## Rollout`, with the merge order. The PR of the current branch
  overlaps too, unless the task continues it.

Run it again only if there was something under `FIX`, or you rewrote a citation or a name, and don't reread or polish the spec after that.

Then give the user a short summary: the base branch, goals, approach (with the visual from the spec),
acceptance criteria and defaults taken. End with:

```text
Reply with changes. To approve, implement, review and draft the PR, start fresh and run:
/clear
/ship-spec <absolute spec path>, based on <the base branch>
```

When the task continues an existing branch, write `, continue on branch <branch>` instead of `, based on <the base branch>`, and
add ` (<PR URL>)` if it has an open PR.

The `/clear` matters: shipping takes hundreds of turns, and each would re-read this whole interview, which
costs more than the planning did.

Anything the user raises becomes a new open question: return to step 4.

## Examples

- "Spec out rate limiting for the export endpoint" → gather, read the endpoint and its callers in one
  turn, draft `specs/export-rate-limit.md`, ask what a 429 means to clients and the limit value
  (user-owned, free text), record the obvious defaults, hand over.
- "Write a spec for fixing #412" → gather with `#412`, cite the failing path, make the acceptance
  criterion a command that reproduces the reported error; if nothing is open, skip the interview.
- "Scope a backfill for invoices missing a tax code" → run a read-only, bounded production count,
  include the invoice IDs from the ticket, and make one acceptance criterion a dry run whose counts
  match it.
- Not this skill: "fix this typo", "implement the spec in specs/x.md" (that is `/ship-spec`),
  "explain how the exporter works".

## Limitations

- Produces a spec only; implementation, review and the PR belong to `/ship-spec`.
- If production can't be queried, those facts stay open questions or `assumed` defaults.
- `check` proves that files and lines cited in the form of step 3 exist, not that the claims about them are true. That
  comparison is yours.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `not inside a git repository` | Ask which repo the task targets, then `cd` there |
| `origin can't be read` | Ask the user to fix the access. If they want to go on without it, ask which branch, run it again with `--base <SHA>` from `git rev-parse origin/<branch>`, and say at hand-over that the base can be old |
| `no such base: HEAD` | The repo has no commits yet: ask the user to make the first one |
| `NO SPECS FOLDER` | Fix the reason shown, or ask the user for a folder outside the repo |
| `NOT READ: gh ...` | If `gh` is logged out, ask the user to run `! gh auth login`; meanwhile list the PR context as an open question |
| A Jira ticket can't be fetched | Ask the user to paste its text; keep its key in Problem / Why |
| `python3` is older than 3.11 | Use a newer one by name (`python3.12 -I ...`), or ask the user to install it. Never `uv run` it |
| Too many questions | They are asking what the code or a default answers: look it up, or move it to `## Defaults` |

## Spec template

Required: Problem / Why, Goals, Non-goals, Acceptance criteria, Open questions.

```md
# <Task title>

## Problem / Why
What problem this solves and why it matters now. URLs of the ticket, issues and PRs.
The base branch and SHA that `gather` printed, and whether the work is a new branch or continues that one (and its PR).

## Goals
Concrete outcomes this task must achieve.

## Non-goals
Explicitly out of scope, to prevent scope creep.

## Constraints
Compatibility, deadlines, dependencies, things that must not change.

## Proposed approach
The strategy at a high level. Lead with the smallest visual that shows the change: a `diff` of the
call, file or component tree against today's code, or a text sequence diagram for a flow across services.

## Meaning of values
What each value the change touches means downstream, exact user-facing wording, and UI states.

## Files and interfaces
Paths, functions, endpoints and tables the change touches.

## Rollout
Prerequisites, and how the code refuses to run without them. Open PRs on the same files, and
the merge order. Ordered run steps, and which services must deploy together. What a revert leaves behind.
For bulk or one-off scripts: the expected number of records and the dry-run command that must reproduce it.

## Acceptance criteria
For a bug: one command, already run, that goes red on the reported symptom (the user's exact error or
wrong output where they see it, not a nearby failure or internal state); the fix makes it green.
Each criterion with the command or test that proves it and what it must show. A test still to be written
counts; name it. The last criterion is an end-to-end check through the real entry point.
For a backfill or repair, one criterion is a full dry run whose counts match Rollout and include the
records the bug report names; a dry run that finds 0 fails it.

## Test seams
The public boundaries the tests go through: existing ones, the highest that reach the behavior, as few as
possible. What each catches and misses. Expected values come from the spec or a worked example, never
recomputed the way the code computes them.

## Defaults
Decisions taken without asking, each with its reason. For each rejected alternative, the blocker and
whether a small change would remove it.

## Open questions
- [ ] Each unresolved item. Before hand-over: only the word `none`, notes go under Defaults.

## Risks
Known unknowns, things likely to go wrong, fallbacks.
```
