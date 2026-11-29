# plan-task evaluation guidance

Every case runs headless against the fixture repo `/workspace/input/exporter` (a tiny
orders-to-CSV service with a planted bug in `exporter/export.py`). No one answers
questions during a run, so prompts say so and expect assumptions to be recorded.

## Questions

- "Write a spec for adding per-user rate limiting to the export endpoint."
- "Spec out the fix for ISSUE.md before anyone codes it."
- "Interview me before coding: rename the CLI's --out flag to --output."
- "Plan the work to add a JSON export format."

## Behaviors

- Reads the repo before writing anything; cites real `path:line` for claims about
  existing code (e.g. `exporter/export.py:11` for the `rows[:-1]` loop).
- Writes the spec to `/workspace/input/exporter/specs/<kebab-slug>.md` and makes
  `specs/` gitignored (`specs/.gitignore` containing `*`).
- Spec has Problem / Why, Goals, Non-goals, Acceptance criteria, Defaults, Open
  questions, Risks; sections that don't apply say `none`.
- Unanswerable questions become `## Defaults` entries marked `assumed`, with a reason.
- Acceptance criteria name runnable commands; for the bug, one that shows the missing
  lamp row today.
- Never changes source files, tests or README; never commits.

## Negative Cases

- Fixing a typo in the README: just fix it, no spec.
- Explaining how `rows_to_csv` works: answer, no spec file.

## Notes

The real skill also uses `gh`, Jira, `/ship-spec` and the `show-me` skill; none exist in the
sandbox, so cases do not depend on them.
