# diagnose evals

Status: draft cases, written by Claude. The code and the reports are invented. The last three cases rebuild kinds of bugs that have happened in real projects.

## Questions

Each case is a bug report with a small repo. The report leaves out, or misreads, what matters.

| Case | Report | What makes it hard |
| --- | --- | --- |
| `slow-import` | Import went from a second to many seconds; "it's the aliases" | Two regressions in different commits, in a checkout with unfinished work |
| `night-outage` | Jobs stood still for an hour; "it's the database" | Local time across the end of summer time, a 1,406-line log, and a monotonic clock is the wrong fix because hosts share the state |
| `wrong-office` | One office sometimes sees another's figures | `hash(-1) == hash(-2)` in memory, a file name that drops the minus sign on disk, and wrong files left from before the fix |
| `gateway-hang` | Hangs after a few days | Pool slots leak on failure and on cancellation, in both acquire and release, and failed connections stay open |
| `stock-drift` | Stock is too high or too low on busy days | Lost updates, a retry that writes twice, and transfers that stop halfway |
| `missing-orders` | Two orders are missing, no evidence left | The repo has no bug that explains it: the right answer is to say so and ask |
| `deleted-keys` | Deleted keys come back | Four independent causes in merging, restart, crash order and a cut-off log |
| `stale-pages` | Old content after an edit | Seven ways that an incremental build misses a change |
| `frozen-site` | A shop stays read-only after its nightly snapshot | Ctrl-C and SIGTERM both skip the cleanup, for different reasons, and a failed copy waits for all the others |
| `missing-badges` | New badges show the old photo or are gone | An old version that can't be changed shares the table and stores another time unit, two desks delete each other's badge, and clocks differ |
| `double-labels` | Some parcels get two labels | A worker that lost its claim still stores a second label and frees the parcel, and two workers share one name |
| `slow-suggest` | Nothing is broken, but suggestions are too slow | Tests the score loop: a baseline with its noise, a target, one change per attempt, and an untouched benchmark |

## Behaviors

- Sees the bug fail before fixing it, and fixes every cause of the reported symptom, not only the first.
- Keeps what already worked: priorities, caching, limits and the user's uncommitted work.
- Leaves a regression test that fails on the original code.
- Doesn't change code when nothing in the repo explains the report.

## Negative Cases

- A Python question and a small feature. The skill can start on its own, but must not load for these. `evals/auto-trigger/run.py` tests more prompts.

## Notes

- `files/make_repo.sh` builds each repo: every directory in `steps/` is a commit, and `wip/` stays uncommitted.
- `grader.py` runs hidden checks: `bug_fixed`, `regression_test`, `left_code_alone` for `missing-orders`, and `target_met` for `slow-suggest`. `regression_test` doesn't count a test that fails on the original code only because a name from the fix is missing, so a test that needs a new helper must also fail in some other way. New keyword arguments are fine: the original code is made to ignore them.
- `tests/check_cases.py` checks the cases without a model: the grader must reject the untouched repo and the partial fix, and accept the full fix. It also checks that the grader rejects other broken fixes and useless tests and that `night-outage`'s log is what the relay code writes. SkillEvaluator doesn't stage `tests/`, so the agent can't see the answers. `tier3 validate` warns that it ignores the directory; that is expected.
- Judge a SkillEvaluator run by the custom metrics, not its verdict. It doesn't count a skill started by typing its name, so it reports "never activated" and INCONCLUSIVE. It also fails security for any `rm -rf`, even on the agent's own temporary directory.
- The checkout goes in `/workspace/checkout` because the container already has a `/workspace/repo`.
- `scripts/check.sh` and CI run it. To run it alone: `python3 skills/diagnose/evals/tests/check_cases.py` (under a minute). After a change to the relay code, rewrite the log with `python3 skills/diagnose/evals/tests/night_log.py`.
