---
name: hillclimb
description: "Improves one number (speed, memory, bundle size, cost, an eval score) over many attempts, keeping only changes that beat the noise. For one slow thing with an unknown cause, use diagnose."
argument-hint: "[the metric, a target, and optionally a limit on attempts]"
disable-model-invocation: true
metadata:
  author: mathias
  tags: [performance, benchmark, optimization]
---

# Hillclimb

One change, one measurement, keep or revert. Never stack untested changes, and never claim a gain from reading the code.

## 1. Agree what counts

Settle these before you edit anything. Use the user's numbers. Ask once, in one question, for what you can't infer; if nobody can answer, take the defaults and say so.

- **Metric:** one number, its unit and which direction is better.
- **Workload:** a realistic case that shows the user's complaint (data size, history, concurrency). If none shows it, fix that first or stop and say so.
- **Target:** a value you can check, such as "p50 under 200 ms". Default: no fixed target; run until another stop rule in section 5 applies, and say so in the report.
- **Attempts:** by default at least 5, so one lucky early win doesn't end the run, and at most 20. If the user's maximum is lower than 5, it is also the minimum.
- **Must not change:** the tests that have to stay green, and any limit on memory, size, accuracy or readability.

**Look for an earlier run** before you build anything. The log folder is `~/.cache/hillclimb/<repo>-<metric>/`. `<repo>` is the folder name of the first entry in `git worktree list` (the main checkout), or of its parent if that entry is a `.bare` folder. Write `<metric>` in lowercase letters, digits and dashes, such as `requests-per-sec`. An earlier session may have named the metric differently, so read the `setup.md` in every `<repo>-*` folder there. Continue a run when its branch and starting commit exist in this repo and the user asks for it, or when they exist, it names this repo's path and the same metric, workload and target, and it has no `finished:` line. If the user didn't ask for it and its `log.tsv` or `setup.md` changed in the last hour, or a `measuring until:` time in `setup.md` hasn't passed, another session may still be working on it: ask, or start a new run if nobody can answer. Otherwise start a new run, in a numbered folder (`-2`, `-3`) if the name is taken.

To continue a run:

1. Reuse its branch, worktree and frozen command. If the worktree is gone, recreate it from the branch and set it up as described below.
2. Look for work the log doesn't have. If a commit's message has the verdict and the before and after of an attempt, add the missing row from it, with any `re-applied from` commit in the note. During a rebuild (section 2), a commit with a `cherry picked from` line is a re-applied one: measure and log it with that old commit in the note. If `setup.md` has a `re-applying:` line and no row has that commit in its note and no new commit names it, uncommitted changes to the files it touches are the unfinished re-apply: save them with `git diff-index -p --binary HEAD -- <those files> > <log folder>/<sha>.patch` (a hook such as RTK can shorten `git diff` into something `git apply` can't read), then undo them (section 4) and apply the commit again. If that commit is the user's own, ask instead: they may be resolving a conflict. The old `void` row, which has it as its own commit, doesn't count. If a new row does have it in its note, remove the line. Show the user anything else, such as uncommitted changes or commits that neither `log.tsv` nor `setup.md` names, and ask what to do with it. Never revert it on your own: it may be the user's. If it stays, commit it before the next attempt, measure it against the version before it and log it as `kept` with the note `user's change`, whatever the result, so no attempt gets the credit. If nobody can answer, leave it alone and start a new run.
3. If the run is finished, agree a new target or attempt limit, write it in `setup.md` with the last id in the log, and remove the `finished:` line. Count attempts from that id. For an eval score whose unseen cases were already run, hold back new cases, or say in the report that the old ones are no longer unseen.
4. Read the log and go on at section 4. If `setup.md` has a `rebuilding:` line, first finish the rebuild from that step (section 2).

For a new run, work on a new branch in its own worktree, so a revert can't touch the user's uncommitted work. A worktree holds only committed files, so run `git status` first: if the code to improve has uncommitted changes, ask whether to include them, and if so commit a copy on the new branch. If nobody can answer, include them and say so. Put the worktree next to the repo, not in a temporary folder. Copy in the gitignored data and env files the workload needs. If the workload writes data, or an attempt could change its database (an index, a migration, a setting), give the run its own database, schema or folder and point the worktrees at it before you run anything, because a copied env file can still name the one the user's checkout uses. Take one snapshot of the data at the start and make every copy from it. If you can't, ask, or stop if nobody can answer. A setting for the whole database server needs a separate server or container for each version; if you can't start one, skip that change and name it in the report. Install dependencies there from the lockfile (`uv sync`, `npm ci`) instead of copying them, because a copied virtualenv can still run the original checkout's code. Check that the workload loads its code from the new worktree and that the complaint shows there too.

Use only local or isolated services, never production or shared staging. Ask before a run that costs money, such as an eval on a paid model, and give the estimated total.

## 2. Build the measurement, then freeze it

For an eval score, tune on one part of the cases and keep the rest unseen until the end. A gain only on the cases you tuned on doesn't count.

1. Write one command that prints the metric, the number of errors and a count of the work done, such as the rows written. If the workload writes data, the command first restores the snapshot into the run's own copy (section 1) and applies the migrations of the code it measures, both outside the timed part, so every run starts from the same state.
2. Check that it can tell cases apart: an easier and a harder workload must give clearly different numbers. If they don't, change the workload or the metric.
3. Vet it with `../benchmark-checklist/SKILL.md`, relative to this skill's folder, if that file exists. Otherwise confirm at least that the work really ran, the output is correct and nothing failed.
4. Measure unchanged code in 3 blocks of at least 5 runs. The median of all runs is the baseline. The noise is the largest difference between two block medians, not the slowest run minus the fastest, which only grows with more runs. If the baseline already meets the target, stop and say so. If the noise is larger than the gain you hope for, use more runs per block or a quieter machine. If the number is exact by nature, such as a bundle size but never a timing, 3 identical runs are enough: the noise is 0, and one run per version is enough from then on.
5. Run the tests that must stay green. If any fail on unchanged code, stop and tell the user, or agree which failures are known, list them in `setup.md` and allow no new ones.
6. Commit the measurement, or keep it in the log folder if the user doesn't want it in the repo. From now on it is frozen. The starting commit is the one you measured as the baseline: the commit that adds the measurement or, if that stays in the log folder, the head of the new branch, including any copy of the user's uncommitted code.

**If the measurement turns out to be wrong,** don't correct it on top of the branch: the older commits would still run the faulty one, and still contain earlier changes that you now reject. Rebuild it instead:

1. Write `rebuilding: step 1` in `setup.md`, remove any `finished:` line, and update the step as you go. Revert any unfinished attempt (section 4). Mark the rows in the log as `void`, with the old verdict in the note. A `void` row may be tried again, but it still counts towards the maximum, which limits the total work, and not towards the minimum. If too few attempts are left, ask for more.
2. In the same worktree, make a new branch from the commit before the measurement, or from the starting commit if the measurement is in the log folder. Keep the old branch. In `setup.md`, write the new branch and the commits to re-apply from the branch you are leaving: every `kept` and `kept-simpler` one and the user's own made after the starting commit, in their old order. Take them from `git rev-list --first-parent --reverse <starting commit>..<old branch>`, so a merge stands for everything it brought in. Don't use `git log`: a hook that shortens output, such as RTK, can leave out commits without saying so. If an earlier rebuild was unfinished, add the commits on its list that have no new row yet.
3. Add the corrected measurement there, install the dependencies again, and reset the database copy and ignored files to this version (section 4, step 3), or the new baseline still has the old gains. Write the new starting commit in `setup.md` first, so an interrupted run can go on from it. Then measure the baseline and write that down too.
4. Re-apply the commits one at a time with `git cherry-pick --no-commit`, and install from the lockfile again when one changes the dependencies. Before each one, write `re-applying: <sha>` in `setup.md`, and remove it when you log the row. Treat each as an attempt in section 4: measure it against the best version on the new branch, keep or revert it, and log a new row with the old commit in the note. Put that commit in the new message too, as `re-applied from <sha>`. If a commit conflicts, undo it (section 4) and make the same change again: with the package manager (`uv add`, `npm install`) in the dependency manifest and lockfile, by hand in other files. Then measure that. If the change makes no sense without one that was rejected, log it as `void` with the old commit and `not re-applied: conflict` in the note. Re-applied commits don't count towards the maximum again. The user's own commits always stay: use `git cherry-pick -x` (with `-m 1` for a merge), measure and log them as in section 1, and ask if one conflicts. When every commit has a new row, remove the `rebuilding:` line.

If you stop in this section, say where the worktree, the branch and the run's own databases and snapshot are, or remove them if they hold nothing the user wants.

## 3. Keep a log

One tab-separated file, `log.tsv` in the log folder from section 1, with a row per attempt:

```text
id  hypothesis  change  before  after  delta  tests  verdict  commit  note
```

The verdict is `kept`, `kept-simpler`, `reverted` or `void`.

Write what a later session needs in `setup.md` next to it: the repo path (the first entry in `git worktree list`), metric, workload, target, minimum and maximum attempts, other limits, measuring command, baseline, worktree, branch, starting commit and any other commit that isn't an attempt, such as a copy of the user's code, plus the run's own databases or data folders with their snapshot, by name and never with a password, the command of each database script, and the held-back cases for an eval score. Before a measurement that may take over an hour, add `measuring until: <latest expected end>`, so another session doesn't take the run for abandoned. Read the log before each attempt so you don't repeat one.

## 4. Loop

1. **Pick one hypothesis that names a mechanism**, such as "the config is parsed again for every row", not "try caching". Profile to find it. For speed, try the cheap kinds first: don't do the work, don't do it twice, do it less often, do it later, do it in parallel, make it cheaper.
2. **Make that one change**, in files git tracks, because nothing else can be committed. Put a database change in a migration. If the repo has none, use a script, and run it wherever these steps apply migrations. Move a setting out of an ignored file such as `.env` into a tracked config file, without secrets, and never force-add the ignored file. If an ignored file must change too, such as a line in `.env` that overrides the new setting, note that edit and its attempt in `setup.md` without any secret, make it in every worktree whose version has the change, and name it in the report. Hand the change to a sub-agent only when the edit is large.
3. **Measure** the best version so far and the new one in the same window, alternating between them, with the frozen command and at least the baseline's blocks and runs (one run each for an exact number). The best version is the last commit logged as `kept`, or the starting commit before the first one; a `kept-simpler` commit doesn't replace it, so small slowdowns can't add up. Keep a second, detached worktree at the best version for the old side, set up the same way as the first (section 1), and install again when its dependencies change. Once a version changes the database, give each version its own copy, with only that version's migrations applied; otherwise the old side gets the change too. Whenever a worktree moves to another version, make its database copy again from the snapshot with that version's migrations, and undo or make the edits to ignored files that `setup.md` lists, to match that version. An old number is no comparison: machines drift. Take the noise from these blocks: work out the largest difference between block medians within one version, for each of the two, and use the larger. Also divide each version's noise by its own median, because noise shrinks as the code gets faster. If either share is more than twice the baseline's share and the noise would decide the verdict (skip this check if a median is 0), the machine was busy: measure again when it is calmer, at most twice. If it is still that noisy, revert the change and write `too noisy` in the note, so it can be tried again. Measure one attempt at a time, because parallel runs disturb each other. Run the tests.
4. **Keep it** only when its median beats the best version's by more than the noise and nothing else got worse: the tests pass, every limit holds, there are no new errors and the work count is the same. When the gain is between half and twice the noise, measure once more with more runs and let that result decide. If `kept-simpler` commits came after the best version, the attempt must also beat the current head without it by more than the noise, measured the same way with that head in a temporary third worktree, so it gets no credit for their gains. Commit it by file name, with the verdict and the before and after in the message. A change that only makes the code simpler may also stay when its median is no worse than the best by more than the noise and nothing else got worse; commit it the same way, as `kept-simpler`. Otherwise revert all of it, by name. From the root of the worktree, unstage everything with `git reset -q`. If the attempt changed tracked files, run `git diff-index -p --binary HEAD -- <changed files> | git apply -R`. Then remove the files you added and check that `git status` is clean. Git doesn't restore ignored files: copy one before an attempt edits it, and if the attempt changed dependencies or caches, install from the lockfile again and clear those caches. If it changed the database, make that copy again from the snapshot, with the migrations of the version you go back to. Never stash, because worktrees share the stash.
5. **Log the row**, also for a reverted attempt.

A gain that breaks behavior never stays.

After three rejected attempts in a row, change direction: profile again, try another kind of change, or combine two near misses as one new attempt.

## 5. Stop

Stop at the maximum. Once the minimum number of attempts is done, stop also when the target is met or when the ideas left cost more than they could gain. Never loosen the target or edit the measurement to get there. If the target is out of reach, say what limits it.

Then measure the starting commit and the final one again, alternating between them, because the machine may have drifted during the run. If you stopped because the target was met and these numbers miss it, go on with the loop unless another stop rule applies. Report these numbers, not the sum of the gains in the log. For an eval score, run the unseen cases on both only now, when you are really stopping. If the gain doesn't hold on them, say so first in the report and offer to revert the commits. If the run goes on after that, hold back new cases, or say in the report that the old ones are no longer unseen.

Write `finished: <date, reason>` in `setup.md` and remove the detached worktree. Keep the run's databases and snapshot, because the run may be continued.

Don't push or open a PR unless the user asks.

## Report

- The metric: start, end, percent change, runs per side, and whether the target was met. If the final version includes the user's own commits, say so here, with their measured gain.
- Attempts: how many were kept, kept-simpler, reverted and void. Count a re-applied one once, with its new verdict.
- One line per kept change, with its own gain and commit. If the user must still apply something to their own setup, such as a migration, a script or a setting, say so and give the command. List the user's own changes separately.
- What limits the number now, and the next idea you would try.
- The path of the log, the branch, and anything not checked. If the run has its own databases or data folders, name them and the snapshot, with the command that removes them.

## Examples

- `/hillclimb p50 of GET /search under 200 ms` → a frozen benchmark, one commit per gain, and a report with the start and end measured side by side.
- `/hillclimb bundle size, at most 8 attempts` → an exact number, so one run per version; stops after 8 attempts at the latest.
- `/hillclimb continue the search latency run` → reads the log and goes on where it stopped.
- Not this skill: "the import got slow yesterday" (use `/diagnose`).

## Limitations

- One metric per run. For two, make the second a limit.
- Finds the best of what it tried, not the best possible.
- A shared or busy machine can hide small gains.
- Advisory: for open-ended scored optimization, prefer Opus 5.6. This skill can't switch the model itself. Revisit, from the dot-agents checkout, with `/retro model-upgrade <previous> <target> skills/hillclimb/SKILL.md` when a new model arrives.
