---
name: hillclimb
description: "Improves one number over many attempts: fixes the measurement first, tries one change at a time, keeps only what beats the noise and reverts the rest. Use for a long push on speed, memory, bundle size, cost or an eval score. For one slow thing with an unknown cause, use diagnose."
argument-hint: "[the metric, a target, and optionally a limit on attempts]"
disable-model-invocation: true
---

# Hillclimb

One change, one measurement, keep or revert. Never stack untested changes, and never claim a gain from reading the code.

## 1. Agree what counts

Settle these before you edit anything. Use the user's numbers. Ask once, in one question, for what you can't infer; if nobody can answer, take the defaults and say so.

- **Metric:** one number, its unit and which direction is better.
- **Workload:** a realistic case that shows the user's complaint (data size, history, concurrency). If none shows it, fix that first or stop and say so.
- **Target:** a value you can check, such as "p50 under 200 ms". Default: no fixed target; run until another stop rule in section 5 applies, and say so in the report.
- **Attempts:** at least 5, so one lucky early win doesn't end the run, and at most 20.
- **Must not change:** the tests that have to stay green, and any limit on memory, size, accuracy or readability.

**Look for an earlier run** before you build anything. The log folder is `~/.cache/hillclimb/<repo>-<metric>/`, where `<repo>` is the folder name of the first entry in `git worktree list` (the main checkout). If it or a numbered one (`-2`, `-3`) exists, read its `setup.md` and `log.tsv`. Continue that run only when `setup.md` names this repo's path, the same workload and target, and a branch that still exists, and has no `finished:` line, or when the user asks you to continue it. Then reuse its branch, worktree and frozen command, revert any change the log doesn't have, and go on at section 4 from the last row. Otherwise start a new run in the next free numbered folder.

For a new run, work on a new branch in its own worktree, so a revert can't touch the user's uncommitted work. A worktree holds only committed files, so run `git status` first: if the code to improve has uncommitted changes, ask whether to include them, and if so commit a copy on the new branch. Copy in the gitignored files the workload needs (data, env files, dependencies), and check that the complaint shows there too.

Use only local or isolated services, never production or shared staging. Ask before a run that costs money, such as an eval on a paid model, and give the estimated total.

## 2. Build the measurement, then freeze it

1. Write one command that prints the metric, the number of errors and a count of the work done.
2. Check that it can tell cases apart: an easier and a harder workload must give clearly different numbers. If they don't, change the workload or the metric.
3. Vet it with `~/.claude/skills/benchmark-checklist/SKILL.md` if that file exists. Otherwise confirm at least that the work really ran, the output is correct and nothing failed.
4. Measure unchanged code in 3 blocks of at least 5 runs. The median of all runs is the baseline. The noise is the largest difference between two block medians, not the slowest run minus the fastest, which only grows with more runs. If the baseline already meets the target, stop and say so. If the noise is larger than the gain you hope for, use more runs per block or a quieter machine.
5. Run the tests that must stay green. If any fail on unchanged code, stop and tell the user, or agree which failures are known, list them in `setup.md` and allow no new ones.
6. Commit the measurement, or keep it outside the repo if the user doesn't want it there. From now on it is frozen. The starting commit is the commit that adds the measurement, or the branch point if it stays outside. If the measurement turns out to be wrong, fix it, measure the baseline again and mark the earlier rows in the log as void. Then measure each kept commit against the one before it, using the fixed command for both, and revert those that no longer pass the keep rule in section 4.

For an eval score, tune on one part of the cases and keep the rest unseen until the end. A gain only on the cases you tuned on doesn't count.

## 3. Keep a log

One tab-separated file, `log.tsv` in the log folder from section 1, with a row per attempt:

```text
id  hypothesis  change  before  after  delta  tests  verdict  commit  note
```

The verdict is `kept`, `kept-simpler`, `reverted` or `void`.

Write what a later session needs in `setup.md` next to it: the repo path, metric, workload, target, limits, measuring command, baseline, worktree, branch and starting commit, plus the held-back cases for an eval score. Read the log before each attempt so you don't repeat one.

## 4. Loop

1. **Pick one hypothesis that names a mechanism**, such as "the config is parsed again for every row", not "try caching". Profile to find it. For speed, try the cheap kinds first: don't do the work, don't do it twice, do it less often, do it later, do it in parallel, make it cheaper.
2. **Make that one change.** Hand it to a sub-agent only when the edit is large.
3. **Measure** the best version so far and the new one in the same window, alternating between them, with the frozen command and at least the baseline's blocks and runs. Keep a second, detached worktree at the best commit for the old side, with the same data files. An old number is no comparison: machines drift. Take the noise from these blocks: work out the largest difference between block medians within one version, for each of the two, and use the larger. Measure one attempt at a time, because parallel runs disturb each other. Run the tests.
4. **Keep it** only when its median beats the best version's by more than the noise, the tests pass and every limit holds. When the gain is between half and twice the noise, measure once more with more runs and let that result decide. Commit it by file name, with the before and after in the message. A change that only makes the code simpler may also stay when its median is no worse than the best by more than the noise, the tests pass and every limit holds; commit it and log it as `kept-simpler`. Otherwise revert all of it, by name: restore each changed file with `git show HEAD:<path> > <path>` and remove the ones you added. Never stash, because worktrees share the stash.
5. **Log the row**, also for a reverted attempt.

A gain that breaks behavior never stays.

After three rejected attempts in a row, change direction: profile again, try another kind of change, or combine two near misses as one new attempt.

## 5. Stop

Stop when the target is met and the minimum number of attempts is done, at the maximum, or when the ideas left cost more than they could gain. Never loosen the target or edit the measurement to get there. If the target is out of reach, say what limits it.

Then measure the starting commit and the final one again, alternating between them, because the machine may have drifted during the run. For an eval score, run the unseen cases now. Report these numbers, not the sum of the gains in the log.

Write `finished: <date, reason>` in `setup.md` and remove the detached worktree.

Don't push or open a PR unless the user asks.

## Report

- The metric: start, end, percent change, runs per side, and whether the target was met.
- Attempts: how many were kept and how many reverted.
- One line per kept change, with its own gain and commit.
- What limits the number now, and the next idea you would try.
- The path of the log, the branch, and anything not checked.

## Limitations

- One metric per run. For two, make the second a limit.
- Finds the best of what it tried, not the best possible.
- A shared or busy machine can hide small gains.
