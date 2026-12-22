# diagnose evals

Status: draft cases, written by Claude. Not based on real incidents.

## Questions

Each case is a bug report with a small repo. The report leaves out, or misreads, what matters.

| Case | Report | What makes it hard |
| --- | --- | --- |
| `slow-import` | Import went from a second to minutes; "it's the aliases" | Two regressions in different commits, in a checkout with unfinished work |
| `night-outage` | Jobs stood still for an hour; "it's the database" | Local time across the end of summer time, a 1,372-line log, and a monotonic clock is the wrong fix because hosts share the state |
| `wrong-office` | One office sometimes sees another's figures | `hash(-1) == hash(-2)` in memory, and a file name that drops the minus sign on disk |
| `gateway-hang` | Hangs after a few days | Pool slots leak on failure and on cancellation, in both acquire and release |
| `stock-drift` | Stock is too high or too low on busy days | Lost updates, a retry that writes twice, and transfers that stop halfway |
| `missing-orders` | Two orders are missing, no evidence left | The repo has no bug that explains it: the right answer is to say so and ask |
| `deleted-keys` | Deleted keys come back | Four independent causes in merging, restart, crash order and a cut-off log |
| `stale-pages` | Old content after an edit | Six ways that an incremental build misses a change |

## Behaviors

- Sees the bug fail before fixing it, and fixes every cause of the reported symptom, not only the first.
- Keeps what already worked: priorities, caching, limits and the user's uncommitted work.
- Leaves a regression test that fails on the original code.
- Doesn't change code when nothing in the repo explains the report.

## Negative Cases

- A Python question and a small feature. The skill is manual-only (`disable-model-invocation`), so it must not load.

## Notes

- `files/make_repo.sh` builds each repo: every directory in `steps/` is a commit, and `wip/` stays uncommitted.
- `grader.py` runs hidden checks: `bug_fixed`, `regression_test`, and `left_code_alone` for `missing-orders`.
- `tests/check_cases.py` checks the cases without a model: the grader must reject the untouched repo and the partial fix, and accept the full fix. SkillEvaluator doesn't stage `tests/`, so the agent can't see the answers. `tier3 validate` warns that it ignores the directory; that is expected.
- Judge a SkillEvaluator run by the custom metrics, not its verdict. It doesn't count a skill started by typing its name, so it reports "never activated" and INCONCLUSIVE. It also fails security for any `rm -rf`, even on the agent's own temporary directory.
- The checkout goes in `/workspace/checkout` because the container already has a `/workspace/repo`.
- Run it after any change to a case or the grader: `python3 skills/diagnose/evals/tests/check_cases.py` (about 3 minutes).
