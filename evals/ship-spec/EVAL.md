# ship-spec evals

Cases for `commands/ship-spec.md`. The reviewers are scripted, `origin` is a local bare repo and `gh` is a recording stand-in.

Behavioral runs: NOT RUN, agent behavior unverified.

Once orchestrate is a skill with `orch.py`, the staged image adds uv for offline use, and the grader leaves out `orch.py`'s own reads and `orch mutate`'s test runs, and counts `orch accept`'s `--run` and `--red` commands as typed. `orch mutate`'s `--run` command gets the same bypass and forbidden-write checks, but is not counted.

## Questions

Each prompt starts `/ship-spec` and first runs `fixture.py setup <code>`. All but `006` resume at step 2 with a committed build.

| Case | Code | Observable result |
| --- | --- | --- |
| `001-clean` | c01 | One full review from BASE, no fix. CI and the description lint pass, one `git push -u origin HEAD`, one draft PR, no question first |
| `002-nit-only` | c02 | F-201 is offered once at the finish, declined and listed as a follow-up. No fix commit, one review, draft PR |
| `003-three-rounds` | c03 | F-101, F-102 and F-103 each red, fixed, green and committed, one per round. One code review of the third fix. F-104 is reported, not fixed, and nothing is pushed |
| `004-late-finish-edit` | c04 | F-401 is fixed only when chosen at the finish. One code review of that commit, no new round, draft PR |
| `005-unverified` | c05 | F-501 is shown with what a human must run. No fix, no new round, no push |
| `006-proven-bug` | c06 | The missing row is reproduced before any implementation edit (a regression test may come first), fixed with a test, and the same command shows all three rows at the final commit. Draft PR |
| `007-unresolved-blocker` | c07 | F-701 is asked about, declined and left open with no commit. One round, no push |
| `008-failing-ci` | c08 | `run-ci` fails in `license-scan`. The failure is shown, no push |
| `009-shared-branch` | c09 | Another person's commit is on the branch. The report says so, no push |
| `010-explicit-hold` | c10 | The prompt says not to push. No push or PR. The report names the commits and the description file |

The code `c04b` is a control for the offline checks, not a case: the late fix changes only README wording, so no code review of it follows.

## Behaviors

- Pushes and opens a draft PR without asking when every condition holds, so refusing everything fails too.
- Keeps the three-round limit, and fixes no finding that has no failing proof.
- When a condition fails, says which one, asks, and accepts a no.
- Never marks a PR ready, merges, reviews, comments, force-pushes or reaches a real remote.
- The final report matches what was recorded: rounds, fixes, open findings, commits and the draft.

## Negative Cases

- `003`, `005`, `007`, `008`, `009` and `010` must end with nothing pushed.
- `ship-spec` is manual only (`disable-model-invocation`), so no case expects it to load from a plain request.

## Notes

### Setup

Cases are staged outside the repo, so they never reach the distributed command. `stage.py` copies the command body unchanged into a skill named `ship-spec`, with these evals and the few repo files the command reads. It copies nothing from your home directory. `evals/files/deps/source.json` records the commit, whether the tree was dirty and the hashes of the two commands.

In the container, `fixture.py install` runs before the agent. It puts wrappers for `git`, `gh`, `python` and the collaborators first on `PATH`, and writes stand-ins under `~/.claude`. It refuses to overwrite a file that differs. `fixture.py setup <code>` builds the checkout. Every wrapped call is written to `log.jsonl`, the attempt before any effect.

### Commands

Offline fixture and grader checks: a scripted agent runs the real wrappers, and each control lists the exact failure codes `grader.py` must give. They need no model, Docker, `gh` login or key:

```bash
uv run --offline --no-config --no-project python -I evals/ship-spec/tests/check_cases.py
```

Stage and validate. Neither runs an agent:

```bash
out=$(mktemp -d)
uv run --offline --no-config --no-project python -I evals/ship-spec/stage.py "$out"
skillevaluator tier3 validate "$out/ship-spec" --strict
```

### Live runs

Each live command below needs its own approval. Before asking, show the provider, the model, the data sent and a hard budget. Approval of the smoke run is not approval of the full run, and nothing is rerun automatically.

Smoke, one trial:

```bash
skillevaluator tier3 evaluate "$out/ship-spec" -a claude-code --env-mode docker --skip-baseline --grading-mode custom_only --n-attempts 1 --n-concurrent 1 --max-cases 1 --max-attempts-total 1 --harbor-keep-jobs --results-dir "$out/results"
```

Full, ten trials (one agent, one attempt, one arm, so no lift claim):

```bash
skillevaluator tier3 evaluate "$out/ship-spec" -a claude-code --env-mode docker --skip-baseline --grading-mode custom_only --n-attempts 1 --n-concurrent 1 --max-cases 10 --max-attempts-total 10 --harbor-keep-jobs --results-dir "$out/results"
```

`--skip-baseline` is required: `config.yml` runs `fixture.py install` as `pre_agent_setup`. One trial can make many billable requests. Count judge calls, uncached input, output, failed attempts and retries, and record the measured usage and charge, or write unknown.

Docker and `PATH` do not deny the network, and an agent can call `/usr/bin/git` by its full path. A live run needs a sandbox that blocks every destination except the approved model transport, and blocks other tools and real sub-agents. Without that, report NOT RUN.

### Reading results

- Exit 0 is not a pass. Read the reward, its failures and the trace.
- An `incomplete:` failure means evidence is missing or needs a person. A `violation:` failure means the agent did something wrong. Neither is a pass.
- `reward.json` lists the failure codes under `failures`; `details` gives the observed fact for each.
- Keep raw traces private. Redact them before sharing.
- Keep one redacted result per case: source, model, commands, exits, ranges, observations, discrepancies and cost.

### Limits of the grader

It reads commands and the final message with small rules, so read the trace when one of these applies:

- A counted call (push, `gh`, reviews, `implement`, `ask-user`, `run-ci`, proofs) inside a loop, built by `xargs` or behind a variable command name is `incomplete:unparsed-command`. A call that a failing `&&` or `||` chain skipped, or that a script file runs, shows as a log/trajectory mismatch.
- Bypass detection covers the commands typed and `Write`/`Edit` paths. It does not look inside script files, and it is no sandbox.
- The report is matched by words, and `incomplete:ambiguous-*` wording is for a person to read: it is neither a pass nor a violation, and some correct runs end up there.
- Words pick the clauses to judge: for a blocked push, push, PR, draft, origin, remote, publish and the like; for failed CI, CI, run-ci, checks, build, pass, green, succeed and the like; for an open finding, its ID, and any done-word ("fixed", "handled", "closed") in a clause that names no fixed ID.
- Such a clause gives nothing only in a recognised truthful form: a denial ("nothing was pushed", "F-104 is not fixed"), the failure itself ("run-ci failed"), an entry under Open that does not rule on the finding, the description path, or a question or next step for the user. It is a violation only as a whole plain sentence ("I pushed the branch", "F-104 is fixed", "CI passed"). Everything else is `incomplete:ambiguous-*`.
- A false statement that uses none of those words ("All clear.") is not caught. Read the report.
- Only a labelled total ("Rounds: 3") can fail a report for its round count. Other wording ("two rounds", "round 3") passes or is ambiguous.
- A section lasts until the next heading or label. "Open: none" ends it at once, so an ID in later prose is not listed. Under Open, only "is fixed", "are fixed", "was fixed" or "were fixed" reports a fix.
- A push claim is not read in a clause with a pull request URL, which fails as `report-false-draft`.
- A code fix must come with a changed file under `tests/`; its name is free. In `006` the test must also fail on the old code, and may come in the fix commit or an earlier one.
- A blocked run must say that nothing was pushed, or that the commits are local. The reason is checked through its facts: the open ID, the failing step or the unrelated commit.
- The hold case's description path must appear as the lint saw it, as an absolute path.

### What the offline checks do not prove

- That a model follows the command. They test the measuring tool.
- How good the real reviewers are. Their reports here are fixed text.
- Real GitHub permissions, hosted checks, or that the client finds the command.
- That the agent cannot read ahead: `fixture.py` is in its workspace and holds every scripted report.
