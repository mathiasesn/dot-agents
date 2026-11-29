# Grading methods

Pick the method that matches the task (Stage 2). Ask the user rather than assuming — many tasks are best served by a mix. Below: when to use each, the `grading` object shape, and how a grader applies it.

## exact_match
**Use when** the correct answer is a single canonical string (short factual answers, normalized labels).
```json
{ "method": "exact_match", "answer": "Paris", "case_sensitive": false }
```
- `answer` (required) — the gold string.
- `case_sensitive` (optional, default false).
**Grade:** pass if the model output, trimmed, equals `answer` (respecting `case_sensitive`).

## multiple_choice
**Use when** the model must pick one option from a fixed set (classification, MCQ).
```json
{ "method": "multiple_choice", "answer": "negative" }
```
- Requires the item to have a top-level `choices` array (≥2 options).
- `answer` (required) — must be exactly one of `choices`.
**Grade:** pass if the model's selected option equals `answer`.

## keyword
**Use when** correctness is about presence/absence of content, not exact wording.
```json
{ "method": "keyword", "must_include": ["refund", "policy"], "must_exclude": ["guarantee"] }
```
- At least one of `must_include` / `must_exclude` must be non-empty.
- `match` (optional): `"all"` (default) or `"any"` for `must_include`.
**Grade:** pass if the output contains the required includes (per `match`) and none of the excludes.

## code
**Use when** a deterministic program can decide correctness (valid JSON, regex, unit test, numeric tolerance).
```json
{ "method": "code", "check": "Output parses as JSON and has a non-empty 'summary' field.", "answer": "" }
```
- `check` (required) — a clear description of the assertion (and/or a snippet) the grader implements.
- `answer` (optional) — reference value if the check compares against one.
**Grade:** run the described check against the output; pass if it returns true.

## llm_judge
**Use when** quality is open-ended (writing, reasoning, tone, helpfulness) and no exact answer exists.
```json
{ "method": "llm_judge", "rubric": "Score 1-5. A 5 fully answers the question, is factually correct, and is concise. Deduct for hedging or padding.", "reference": "optional ideal answer" }
```
- `rubric` (required) — the scoring instructions given to the judge model.
- `reference` (optional) — an ideal/example answer the judge can compare against.
**Grade:** a judge model reads the input, the output, and the rubric, then returns a score/verdict. Tip from practice: have the judge reason first, then emit the score.

## mixed
Not a method itself — set a `grading_default`, then give individual items their own `grading` object using any of the methods above. The README will note which methods appear and how many items use each.

---

## README grading section

The writer builds the README's "How to grade" section automatically from the method(s) present, using the descriptions above. Whoever runs the eval should: load the JSONL, send each `input` to the system under test, then apply the item's `grading` object as described. Report pass rate overall and per `category`/`difficulty` if those tags are present.
