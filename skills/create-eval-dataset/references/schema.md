# Schema

Two things are documented here: the **spec** you assemble and pass to `save_dataset.py`, and the **JSONL record** the script writes out (one per line).

## The spec (input to the writer)

Assemble this as a single JSON object and write it to a temp file (e.g. `/tmp/eval_spec.json`):

```json
{
  "name": "sentiment-classification",
  "task_description": "Classify a customer review as positive, negative, or neutral.",
  "grading_default": { "method": "multiple_choice" },
  "readme": {
    "purpose": "Measure whether a model correctly classifies review sentiment.",
    "how_to_run": "For each line, send `input` to the model and grade its answer against `grading`.",
    "notes": "Seed items were hand-labeled by the user during creation."
  },
  "examples": [ /* array of example objects, see below */ ]
}
```

- `name` — becomes the filename (`<name>.jsonl`); keep it lowercase-with-hyphens.
- `task_description` — one or two sentences.
- `grading_default` — the method chosen in Stage 2; applied to any item that omits its own `grading`.
- `readme` — optional free-text sections. If omitted, the writer fills sensible defaults from `task_description`.
- `examples` — the items (seed + generated).

## Example object (inside the spec)

```json
{
  "id": "ex_001",
  "input": "Review: 'Shipping was fast but the product broke in a week.'\nClassify as: positive, negative, or neutral.",
  "choices": ["positive", "negative", "neutral"],
  "grading": { "method": "multiple_choice", "answer": "negative" },
  "seed": true,
  "category": "mixed-signal",
  "difficulty": "medium"
}
```

Field notes:
- `id` — unique string. If omitted, the writer assigns `ex_001`, `ex_002`, …
- `input` — required. The full prompt/question shown to the model being evaluated.
- `choices` — required for `multiple_choice`, otherwise omit.
- `grading` — the per-item grading object (see grading-methods.md for the shape of each method). If omitted, `grading_default` is used, which then still needs the method's required fields present.
- `seed` — `true` for the human-labeled calibration items from Stage 3; `false`/omitted otherwise.
- `category`, `difficulty` — optional tags for slicing results later.

## The JSONL record (output)

Each line of `<name>.jsonl` is one normalized example object, self-contained so the file can be graded without any external config:

```json
{"id": "ex_001", "input": "...", "choices": ["positive","negative","neutral"], "grading": {"method": "multiple_choice", "answer": "negative"}, "seed": true, "category": "mixed-signal", "difficulty": "medium"}
```

The writer guarantees: unique non-empty `id`, non-empty `input`, a valid `grading` object per its method, and `choices` present iff the method is `multiple_choice`.
