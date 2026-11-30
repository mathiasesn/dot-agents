---
name: create-eval-dataset
description: Interactively build an evaluation dataset (test set) for a specific task, saved as JSONL with a README. Guides the user through a task interview, asks which grading method fits, co-creates a few human-labeled calibration examples, generates the full set anchored on them, and saves it to a location the user confirms. Use this whenever the user wants to create, build, or generate an eval, evaluation dataset, test set, benchmark, golden set, or example/test cases for checking a model, prompt, or agent on a task — even if they don't use the word "eval".
---

# Eval Dataset Builder

Build a task-specific evaluation dataset the user can later run a model, prompt, or agent against. The output is a JSONL file (one example per line) plus a README explaining what it is and how to grade it.

Work through the five stages in order. Ask before generating: a small, well-targeted eval teaches more than a large vague one. Always ask at four points: the task interview (Stage 1), the grading method (Stage 2), labeling the calibration examples (Stage 3), and the save location (Stage 5).

## Stage 1 — Interview the task (always ask)

Never skip this. Elicit at minimum:
1. **What is being evaluated** and what it is supposed to do (the model / prompt / agent).
2. **Input shape** — what one input or question looks like, plus any context supplied.
3. **What "good" looks like** — the criteria that separate a right answer from a wrong one.
4. **Scope and edge cases** — categories, difficulty levels, tricky cases to cover.
5. **Size** — roughly how many examples they want (default to ~20 if unsure).

Use the multiple-choice question tool for choices (`AskUserQuestion` in Claude Code, `ask_user_input` on claude.ai); use free text for open descriptions. Ask a few questions at a time, not all at once.

## Stage 2 — Choose a grading method (always ask)

The right method depends on the task, so ask rather than assume. Offer these, explaining each briefly — full details and per-method schema are in [references/grading-methods.md](references/grading-methods.md):

- **Exact match / multiple choice** — deterministic, code-graded. Good for classification, multiple-choice, short factual answers.
- **Keyword / contains** — output must include (or must not include) certain strings.
- **Code-graded check** — a custom assertion (valid JSON, passes a test, matches a regex).
- **LLM-as-judge (rubric)** — a model grades the output against a written rubric. Good for open-ended or quality-of-writing tasks.
- **Mixed** — different items use different methods.

Record the choice as the dataset default. Individual items may override it.

## Stage 3 — Co-create calibration examples (the run-through)

Generate just **3–5 draft examples** and walk the user through them one at a time. The point is to anchor your understanding of the task before generating the rest — this small labeled seed set is what keeps the full dataset on target.

For each draft item, present the question with 2–3 candidate answers labelled a / b / c **and** a "type your own" option (use the multiple-choice question tool where possible). The user does two things:
- **Curate** — keep, tweak, or reject the item.
- **Label** — confirm which answer is correct, or type the gold answer / rubric.

Mark each confirmed item with `"seed": true`. After the run-through, reflect back what you learned; if a correction changed your understanding of the task, revise your plan before continuing.

## Stage 4 — Generate the full dataset

Using the seed examples as anchors, generate the remaining items up to the target size. Cover the categories and edge cases from Stage 1, keep every item consistent with the chosen grading method, and conform to the schema in [references/schema.md](references/schema.md). Favour variety over near-duplicates.

## Stage 5 — Confirm the location and save (always ask where)

Default to the current working directory, but **always confirm the path first** — ask for a target folder and a dataset name. Then write the assembled spec to a temp file and run the writer from this skill's directory (the directory containing this SKILL.md), not the user's repo:

```bash
python3 scripts/save_dataset.py --spec /tmp/eval_spec.json --out-dir <confirmed-dir>
```

The script validates every record against its grading method and writes `<confirmed-dir>/<name>/<name>.jsonl` plus a `README.md` beside it. It refuses to overwrite existing files; if it does, ask the user for a new name or whether to overwrite, and pass `--force` only on a yes. Report the final file paths and a short count summary (total items, seed items, categories). If validation fails, fix the flagged items and re-run — do not hand over an invalid dataset.

## References
- Record schema and the spec format the writer expects: [references/schema.md](references/schema.md)
- Grading methods, when to use each, and README grading instructions: [references/grading-methods.md](references/grading-methods.md)
