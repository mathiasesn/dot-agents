---
name: no-comments
description: "Strip comments from a diff or files with the comment-sicko agent, then fix the workarounds those comments excused. Use when the user runs /no-comments or asks to purge comments, kill workaround comments, or turn `do not remove` comments into enforced checks. Not a general code review."
disable-model-invocation: true
---

# No comments

Spawn the `comment-sicko` agent to delete comments in scope, audit its report, fix the code its `MUST KILL` flags name, and offer to encode claimed constraints as checks.

Terms:
- `MUST KILL`: a sicko flag on a code symbol whose comment was hiding a problem in our code (a surprise to reshape, or a suppression that hides a real bug).
- Keep: a comment the sicko left because it matches its exception list (license, foreign-dependency gotcha, `prettier-ignore`, public API doc, issue/RFC link).

## Prerequisites

- Agent `~/.claude/agents/comment-sicko.md`; skills `why`, `architect`, `principle-fix-root-causes`, `principle-redesign-from-first-principles`.
- The Skill tool can launch only `why` of those four skills. Where a step names one, read `~/.claude/skills/<name>/SKILL.md` and follow it.
- A git repo with a diff, or files named by the caller.

## Scope

The caller's files or diff. Otherwise `git diff main...` plus the working tree (base `main` unless the caller names another).

## Steps

1. **Spawn.** `Agent` with `subagent_type: "comment-sicko"` and the scope. Do not restate its rules.
2. **Audit its report and diff.** Reject the report if it:
   - edits application code, or touches files outside scope;
   - deletes a comment that matches its exception list exactly;
   - gives a `MUST KILL` reason that is false for the code;
   - flags intentional code we keep as guilty.

   Then:
   - Reshape flags on our-code surprises stay actionable. Do not restore those comments.
   - Check for lint and TypeScript suppressions in scope it missed. Ones guarding correctness or safety become `MUST KILL`.
   - Restore a deletion only when it matches an exception exactly and you can show why in scope.
   - For thin `IMPORTANT` or `do not remove` kills or keeps, trace the symbol or run `/why` before accepting. Ambiguous kill: stays deleted. Refuted or ambiguous keep: delete it.
   - On a rejected report, revert its edits and rerun once, naming the failure. If the rerun is also rejected, report it open and fail `/no-comments`.
3. **Trivial fixes.** Delete the dead path, drop the parameter, or call the real API. If any fix needs a new shape, run `/architect` once over the accepted set and its surrounding code. Stop at the sketch.
4. **Root-cause fixes.** Implement the smallest root-cause fix in scope and remove every named workaround. If the root cause is out of scope, land the smallest in-scope fix and report the rest open. The principle skills guide intent only; they never widen scope. No symptom guards. Do not delete build artifacts (`__pycache__`, caches) after verifying.
5. **Constraint comments** (`do not remove`, `do not change wording`, `talk to X before changing`) that are not keeps: offer the cheapest in-scope type, runtime assert, test or CI lint that enforces it. Wait for approval (unattended or eval runs need the caller's pre-approval). Approved: encode, then delete the comment. Otherwise: delete it, report the constraint as unenforced, sketch the out-of-scope work.
6. **Report** (format below).

## Examples

Invocations: `/no-comments` (diff vs `main`), `/no-comments src/billing/`, `/no-comments base=develop`.

Constraint comment, step 5:

```py
# do not change wording, the mobile app matches on this string
ERR_EXPIRED = "Session expired"
```

Offer: a test asserting `ERR_EXPIRED == "Session expired"` with the reason in its name. Approved: add the test, delete the comment. Declined: delete it, report "ERR_EXPIRED wording unenforced; real fix is an error code the app matches on".

Workaround comment, step 4. `/no-comments src/billing/` on a file with:

```ts
// HACK: retry twice because createInvoice sometimes returns null, do not remove
const inv = (await createInvoice(o)) ?? (await createInvoice(o));
```

`createInvoice` is ours, so the sicko deletes the comment and flags `createInvoice MUST KILL: returns null instead of throwing`. Step 4 makes `createInvoice` throw on failure and drops the double call. Had the null come from a vendor SDK, the comment would be a keep.

## Report format

```
Deleted: <n> comments in <files>
Restored: <comment @ path:line — exception> | none
Reruns: <0|1> (<failure named>)
Architect sketch: <summary> | not needed
Fixes: <path:line — what changed>
Encoding offers: <constraint — offered check — approved?>
Unenforced constraints: <list> | none
Open: <out-of-scope root causes, rejected reports>
```

## Limitations

- Comments only; it does not review logic or style.
- Fixes stay inside scope; wider root causes are reported, not fixed.
- A second rejected sicko report fails the run rather than looping.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `comment-sicko` agent not found | Restore `~/.claude/agents/comment-sicko.md`. |
| Empty scope (no diff vs `main`) | Pass files or a base branch explicitly. |
| Sicko edits code or out-of-scope files | Reject per step 2; revert and rerun once. |
