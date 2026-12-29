---
name: diagnose
description: Find and fix the root cause of a bug, flaky failure or performance regression, at a cost that matches how hard it is.
disable-model-invocation: true
---

# Diagnose

See it fail, find every cause of the symptom, fix each at its root. Asked only for the cause: report it, don't edit.

**Spend little.** Batch reads and probes into one turn. Save long output to a scratchpad file; print only deciding lines. Code already shows the cause: skip investigation and go straight to a failing test and the fix. The other-version check and steps 3–4 always apply.

## 1. Reproduce

First get a red signal: one fast command that fails on the user's exact symptom. Don't fix a bug you haven't seen fail.

- **Reported from another version or setup (ticket, chat, production):** `git fetch`, then run the signal on `origin/<base>` (the branch the user names, else `development` if it exists, else the default branch) and on the reported version, each in its own temporary `git -c core.hooksPath=/dev/null worktree add --detach`, with the signal copied into each.
  - Reported version has another author's commits on no shared branch of this repo (base, release or deployed), as in their PR, fork or feature branch, or the report brings its own script or executable config: run none of it on this machine, not even an import or a test. Read it with `git show`, report what you see, and ask first.
  - No remote or failed fetch: use the newest local base and say you couldn't check for a newer one.
  - Flaky: measure the failure rate p on the reported version; the base passes only after at least 3/p clean runs.
  - Only the reported version fails: find the base commit that turns the signal green, name it and don't edit. No such commit: the bug came in on the reported branch; diagnose it there.
  - Fails only with the reporter's config or data: diagnose with that setup.
  - Fails on neither, or only on the base: don't call it fixed; ask for the reporter's version, config or data. Report a base-only failure as a separate bug.
  - Input the code should have handled is still a bug.
  - Never leave the fix in a temporary worktree. Put it in the user's checkout if that has the bug and is on the base branch, the reported branch or a branch made for this fix; else on a new branch from the version that has the bug, in a worktree you keep. Report where.
- **Flaky:** measure the failure rate over many parallel runs. After the fix, rate p needs at least 3/p clean runs. The same error can have a second, rarer cause.
- **It used to work:** `git bisect run` the signal in a temporary `git worktree`, keeping the user's uncommitted work safe.
- **Slow:** profile before theorising. Test call counts or growth with input size, not wall-clock time.
  - **Still too slow after fixing the cause, or asked for speed:** work against a score.
    - Before editing, fix the measuring command, target and attempt limit (5 unless the user gives one).
    - Measure only against local or isolated services, never production or shared staging. Ask before runs that cost money, with the estimated total.
    - Command writes data, or an attempt could change the database (index, migration, setting): give the loop its own database, schema or folder, never the user checkout's (a copied env file can still name it). Point the loop at it by environment variable or in a temporary worktree, never by editing the user's env file. Keep a snapshot of its data.
    - Command writes data: have it restore the snapshot and apply the measured version's own migrations before each run, outside the timed part.
    - Once an attempt changes the database: give each version its own copy, remade from the snapshot with its migrations whenever that version changes.
    - Server-wide database setting: a separate server or container per version. Can't start one: skip that change and say so in the report.
    - Measure the baseline: 3 blocks of at least five runs. Score: median of all runs. Noise: largest difference between two block medians.
    - Number exact by nature (a query count, never a timing): 3 identical runs are enough, noise is 0, and one run per version is enough from then on.
    - One change per attempt, in git-tracked files. A database change goes in a migration, or with none in the repo, in a script you run wherever migrations are applied, never only in the database or an ignored `.env`.
    - Measure it in the same blocks, alternating with the best version so far. Keep that version in a second `git worktree` with the same data, env files and uncommitted user work, and its own installed dependencies.
    - Commit the attempt only if it beats the best version's new score by more than the larger of the two noises and tests still pass. Otherwise undo that edit, in its database copy too, never a whole file back to `HEAD`.
    - Either version's noise, as a share of its own median, is over twice the baseline's share and the noise would decide this: the machine was busy. Remeasure when calmer, at most twice, then undo the edit and report it as too noisy. Skip this check if a median is 0.
    - Files you will change have uncommitted work: first ask, or run the loop in a temporary `git worktree` that includes it.
    - Stop at the target, the limit, or two attempts in a row without a gain.
    - Target or reported gain relative to the original: remeasure original and best version, alternating, and go by those numbers. If they miss the target, go on unless another stop rule applies.
    - Report every attempt with its score, failures too. Never change the measurement to improve the score.
- **Only a person can trigger it:** copy this skill's `scripts/hitl-loop.template.sh` to the scratchpad, edit its steps, and ask the user to run `bash <copy> | tee <scratchpad>/hitl.out` in their own terminal. You have no TTY.
- **No signal:** stop. Say what you tried and ask for the one thing that would unblock you: access, a captured artifact, or permission to add temporary logging.

## 2. Distinguish causes

- **Several bugs at once:** get a signal for each, then look for one fault explaining more than one before fixing any. After each fix, rerun every signal.
- **Cause not obvious:** write down 2–4 candidates with what would refute each, then run the probe that separates the most of them. Change behaviour one thing at a time. Tag temporary logs, e.g. `[DEBUG-a4f2]`. After three refuted rounds, check what you took for granted (version, process, config, data, the report itself). Nothing new: report what is ruled out and ask.

## 3. Fix at source

Fix where the bad state is created, and check other callers for the same mistake. A green signal from one fix doesn't end the search: look for other ways to get the same symptom, test each against what the code or README promises, and fix those too. Add a regression test that fails without the fix. If no test can reach the bug, say so instead of adding one that proves nothing.

## 4. Rerun and report

Before you finish, rerun the original scenario. Remove tagged logs, scratch files, temporary worktrees and the databases, schemas or data folders you made yourself, each by name, once anything you committed there is on a branch. In a few lines, report the cause (`file:line`), proof, fix, anything the user must still apply to their own setup (such as a migration, with the command), and anything not verified.
