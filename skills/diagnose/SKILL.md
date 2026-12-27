---
name: diagnose
description: Find and fix the root cause of a bug, flaky failure or performance regression, at a cost that matches how hard it is.
disable-model-invocation: true
---

# Diagnose

See it fail, find every cause of the symptom, fix each at its root. If the user asked only for the cause, report it and don't edit.

**Spend little.** Batch reads and probes into one turn. Send long output to a file in the scratchpad and print only the lines that decide something. If the code already shows the cause, skip the investigation steps and go straight to a failing test and the fix. The check for a report from another version, **Fix where the bad state is created** and **Before you finish** always apply.

**Get a red signal first:** one fast command that fails on the user's exact symptom. Don't fix a bug you haven't seen fail.

- **Reported from another version or setup (a ticket, a chat, production)?** `git fetch`, then run the signal on `origin/<base>` (the branch the user names, else `development` if it exists, else the default branch) and on the reported version, each in its own temporary `git -c core.hooksPath=/dev/null worktree add --detach` (copy the signal into both). If the reported version has another author's commits that are on no shared branch of this repo (base, release or deployed), as in their PR, fork or feature branch, or the report brings its own script or executable config, run none of it on this machine, not even an import or a test: read it with `git show`, report what you see, and ask first. No remote, or the fetch fails? Use the newest base you have locally, and say you couldn't check for a newer one. If it is flaky, measure the failure rate p on the reported version; the base passes only after at least 3/p clean runs. If only the reported version fails, find the base commit that turns the signal green: name it and don't edit. If there is none, the bug came in on the reported branch: diagnose it there. If it fails only with the reporter's config or data, diagnose it with that setup. If it fails on neither, or only on the base, don't call it fixed: ask for the reporter's version, config or data. Report a failure only on the base as a separate bug. Input the code should have handled is still a bug. Never leave the fix in a temporary worktree: put it in the user's checkout if that has the bug and is on the base branch, the reported branch or a branch made for this fix, else on a new branch from the version that has the bug, in a worktree you keep, and report where it is.
- **Flaky:** measure the failure rate over many parallel runs. After the fix, a rate of p needs at least 3/p clean runs. The same error can have a second, rarer cause.
- **It used to work:** `git bisect run` with the signal, in a temporary `git worktree` so the user's uncommitted work is safe.
- **Slow:** profile before theorising. Test call counts or growth with input size, not wall-clock time.
  - **Still too slow after the cause is fixed, or asked to make it faster?** Work against a score. Before editing, fix the command that measures it, the target and a limit on attempts (5 unless the user gives one), and measure the baseline in 3 blocks of at least five runs. The score is the median of all runs, and the noise is the largest difference between two block medians. Change one thing per attempt. Measure it in the same blocks, alternating with the best version so far, because an old score is no comparison. Keep that version in a second `git worktree` with the same data, env files and uncommitted user work, and its own installed dependencies. Commit it only if it beats the best version's new score by more than the larger of their two noises and the tests still pass; otherwise undo that edit, never a whole file back to `HEAD`. If the files you will change have uncommitted work, first ask, or run the loop in a temporary `git worktree` that includes it. Stop at the target, at the limit, or after two attempts in a row without a gain. Report every attempt with its score, the failed ones too. Never change the measurement to improve the score.
- **Only a person can trigger it:** copy `scripts/hitl-loop.template.sh` from this skill's directory to the scratchpad, edit its steps, and ask the user to run `bash <copy> | tee <scratchpad>/hitl.out` in their own terminal. You have no TTY.
- **No signal:** stop. Say what you tried and ask for the one thing that would unblock you: access, a captured artifact, or permission to add temporary logging.

**Several bugs at once?** Get a signal for each, then look for one fault that explains more than one of them before fixing any. After each fix, rerun every signal.

**Cause not obvious?** Write down 2–4 candidates with what would refute each, then run the probe that separates the most of them. Change behaviour one thing at a time. Tag temporary logs, e.g. `[DEBUG-a4f2]`. After three refuted rounds, check what you took for granted (version, process, config, data, the report itself). If that gives nothing new, report what is ruled out and ask.

**Fix where the bad state is created,** and check other callers for the same mistake. One fix that turns the signal green doesn't end the search: look for other ways to get the same symptom, test each against what the code or README promises, and fix those too. Add a regression test that fails without the fix. If no test can reach the bug, say so instead of adding one that proves nothing.

**Before you finish,** rerun the original scenario and remove tagged logs, scratch files and temporary worktrees, once anything you committed there is on a branch. Report the cause (`file:line`), the proof, the fix, and anything not verified, in a few lines.
