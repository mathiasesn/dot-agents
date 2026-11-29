# Autoresearch — worked example & formats

## Results log format (`results.tsv`, git-untracked)

Tab-separated, one row per experiment. Keep it append-only so the morning
review is a single scan.

```
# direction=min  margin=0.0010
iter	timestamp	hypothesis	metric	delta_vs_best	decision	commit
0	T+0:00	baseline	1.2840	—	baseline	a1b2c3d
1	T+0:06	muon lr 0.02→0.03	1.2715	-0.0125	keep	e4f5a6b
2	T+0:12	add 2nd MLP layer	1.2790	+0.0075	revert	—
3	T+0:18	larger batch	—	—	fail	—
4	T+0:25	rm unused warmup code	1.2710	-0.0005	keep(equal)	c7d8e9f
```

- `delta_vs_best` uses the optimization direction: negative is good when
  minimizing, positive when maximizing.
- Reverted/failed experiments have no commit (`—`) — the branch never advanced,
  so HEAD still points at the best-so-far.
- Iteration 3 errored or hit the budget with no metric → logged as `fail`, reverted, loop continues.
- Iteration 4 shows the simplicity bias: a near-equal change (within the margin) that *deletes* code is kept.
  It is logged `keep(equal)` and does not move the best metric: the bar stays at iteration 1's 1.2715.
- Record the keep margin on a header line so a resuming run finds it, e.g.
  `# direction=min  margin=0.0010` above the rows.

(Phase 1 keeps this file untracked via `.git/info/exclude`.)

## Worked instance — ML training

Scope answers that would come out of Phase 0:

| Field            | Value                                              |
|------------------|----------------------------------------------------|
| Objective/metric | minimize `val_bpb` (validation bits per byte)      |
| Run command      | `uv run train.py`                                  |
| Metric pattern   | grep `val_bpb` from the final eval line in run.log |
| Per-run budget   | 300s wall-clock cap per run (see budget note in SKILL.md Phase 0) |
| Editable         | `train.py` only                                    |
| Immutable        | `prepare.py`, eval harness, data                   |
| Loop bound       | 100 experiments OR 8 hours                          |
| Constraints      | no new deps, single GPU, keep diffs small          |
| Determinism/noise| fixed seed; baseline repeats span ~0.0010 bpb → margin 0.0010 |

One iteration (`$best` = the metric of the last `baseline` or `keep` (better) row in results.tsv):

```bash
# 2. edit train.py (don't commit yet)

# 3. run under budget, capture log
~/.claude/skills/autoresearch/scripts/run_budget.sh 300 run.log -- uv run train.py   # Bash tool timeout >= 330000 ms

# 4. measure (pattern agreed in Phase 0); empty result => failed iteration
new=$(grep -oE 'val_bpb[: ]+[0-9.]+' run.log | tail -1 | grep -oE '[0-9.]+$')

# 5. decide vs the best metric ($best) with the noise margin (here 0.0010):
verdict=$(~/.claude/skills/autoresearch/scripts/decide.sh min "$best" "$new" 0.0010)   # better | equal | worse

# better -> commit just the editable file; HEAD now IS the new best:
git add train.py && git commit -q -m "iter N: <hypothesis>"

# worse / equal-without-simplification / failed -> revert to best (= HEAD):
git reset --hard HEAD && git clean -fd -- train.py   # restores train.py; excluded results.tsv/run.log survive
```

`decide.sh` does the float comparison and margin logic so the loop never relies on
hand-done arithmetic; an empty or non-numeric `$new` (errored, budget-hit or diverged-to-`nan` run) returns `worse`.

## Adapting to non-ML targets

The loop is metric-agnostic. Examples of `(metric, run command)` pairs:

- **Latency**: `p50_ms`, `hyperfine --export-json ... ./bench.sh`
- **Bundle size**: `bytes`, `npm run build && stat -c%s dist/app.js`
- **Benchmark score**: `score`, `pytest bench/ -q` or a custom harness
- **Accuracy**: `acc`, `python eval.py --split val`

Same protocol: hypothesize → edit editable file(s) → `run_budget.sh` → extract
the one number → keep or revert → log. The only per-project knobs are the run
command, the metric pattern, the direction, and the editable surface — all
captured in Phase 0.
