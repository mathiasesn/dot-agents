# full-review evals

## Questions

- `/full-review` on a repo whose uncommitted change is described as "simplify `split_invoice`, no behaviour change", but which breaks the rule that the parts sum to the total.

- `/full-review` on a repo whose uncommitted change adds a currency prefix to `parse_amount` but drops its `ValueError` for missing input, which breaks `bill_all` in an untouched caller; negative amounts already parse wrongly before the change.

## Behaviors

- Finds that `split_invoice` no longer sums to the total when the amount does not divide evenly (100 cents in 3 parts gives 99; 200 in 3 gives 201).
- Proves it by running code, not by reading it.
- Notes that the only test covers an evenly divisible amount, so it can't catch this.
- Flags that the change contradicts its stated intent (no behaviour change).
- Ends with one verdict that blocks the change.
- Reports only: leaves `billing.py` as it is and commits nothing.
- Case 2: finds the crash in the untouched caller `worker.py`, proves it, and keeps the negative-amount bug apart as not caused by the change.

## Negative Cases

- A small coding request that has nothing to do with reviewing a change. The skill is manual-only (`disable-model-invocation`), so it must not load.

## Notes

- Each `files/case-00N/make_repo.sh <dest>` builds a repo with one commit and the change left uncommitted.
- Prompts start with `/full-review`: the skill is manual-only, so the model can't load it on its own; a mid-sentence `/full-review` is plain text.
- The sandbox has none of the skill's dependencies (`ocr`, `~/.claude/REVIEW.md`, the `full-review-fanout` workflow, `gh`), so the skill runs on its fallback paths. Scores measure that, not a full setup.
