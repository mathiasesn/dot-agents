#!/usr/bin/env python3
"""Validate an eval spec, write it as JSONL, and generate a README.

Usage:
    python3 save_dataset.py --spec /tmp/eval_spec.json --out-dir ./evals [--force]

Writes <out-dir>/<name>/<name>.jsonl and <out-dir>/<name>/README.md, and refuses
to overwrite either unless --force is given.

See ../references/schema.md for the spec format and ../references/grading-methods.md
for grading object shapes. Standard library only.
"""
import argparse
import json
import os
import re
import sys
from datetime import date

VALID_METHODS = {"exact_match", "multiple_choice", "keyword", "code", "llm_judge"}

METHOD_HOWTO = {
    "exact_match": "Compare the trimmed model output to `grading.answer` "
                   "(case-insensitive unless `case_sensitive` is true). Pass on equality.",
    "multiple_choice": "The model picks one of `choices`. Pass if its choice equals `grading.answer`.",
    "keyword": "Pass if the output contains the required `must_include` terms "
               "(all, or any if `match` is 'any') and none of `must_exclude`.",
    "code": "Run the assertion in `grading.check` against the output; pass if it holds.",
    "llm_judge": "A judge model scores the output against `grading.rubric` "
                 "(reason first, then emit the score).",
}


def fail(msg):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def resolve_grading(item, default):
    grading = item.get("grading")
    if grading is not None and not isinstance(grading, dict):
        fail(f"grading must be an object, got {type(grading).__name__}")
    g = dict(grading or {})
    if "method" not in g and default:
        # inherit method + any shared default fields
        g = {**default, **g}
    return g


def validate_item(idx, item):
    """Return (normalized_item, method) or raise ValueError with a clear message."""
    errs = []
    iid = item.get("id") or f"ex_{idx+1:03d}"
    text = item.get("input")
    if not isinstance(text, str) or not text.strip():
        errs.append("missing/empty `input`")
    seed = item.get("seed", False)
    if not isinstance(seed, bool):
        errs.append("`seed` must be a boolean")
    for tag in ("category", "difficulty"):
        if item.get(tag) is not None and not isinstance(item[tag], str):
            errs.append(f"`{tag}` must be a string")

    g = item["_grading"]
    method = g.get("method")
    if method not in VALID_METHODS:
        errs.append(f"grading.method must be one of {sorted(VALID_METHODS)}, got {method!r}")
        raise ValueError(f"item {iid}: " + "; ".join(errs))

    norm_g = {"method": method}

    if method == "exact_match":
        ans = g.get("answer")
        if not isinstance(ans, str) or ans == "":
            errs.append("exact_match needs a non-empty `answer`")
        else:
            norm_g["answer"] = ans
            case_sensitive = g.get("case_sensitive", False)
            if not isinstance(case_sensitive, bool):
                errs.append("exact_match `case_sensitive` must be a boolean")
            else:
                norm_g["case_sensitive"] = case_sensitive

    elif method == "multiple_choice":
        choices = item.get("choices")
        if not isinstance(choices, list) or len(choices) < 2:
            errs.append("multiple_choice needs a `choices` list with >= 2 options")
        ans = g.get("answer")
        if isinstance(choices, list) and ans not in choices:
            errs.append("multiple_choice `answer` must be exactly one of `choices`")
        norm_g["answer"] = ans

    elif method == "keyword":
        inc = g.get("must_include")
        exc = g.get("must_exclude")
        inc = [] if inc is None else inc
        exc = [] if exc is None else exc
        if not isinstance(inc, list) or not all(
            isinstance(x, str) and x for x in inc
        ):
            errs.append("keyword `must_include` must be a list of non-empty strings")
            inc = []
        if not isinstance(exc, list) or not all(
            isinstance(x, str) and x for x in exc
        ):
            errs.append("keyword `must_exclude` must be a list of non-empty strings")
            exc = []
        if not inc and not exc:
            errs.append("keyword needs a non-empty `must_include` and/or `must_exclude`")
        norm_g["must_include"] = inc
        norm_g["must_exclude"] = exc
        norm_g["match"] = g.get("match", "all")
        if norm_g["match"] not in ("all", "any"):
            errs.append("keyword `match` must be 'all' or 'any'")

    elif method == "code":
        chk = g.get("check")
        if not isinstance(chk, str) or not chk.strip():
            errs.append("code needs a non-empty `check` description")
        else:
            norm_g["check"] = chk
        if "answer" in g:
            norm_g["answer"] = g["answer"]

    elif method == "llm_judge":
        rub = g.get("rubric")
        if not isinstance(rub, str) or not rub.strip():
            errs.append("llm_judge needs a non-empty `rubric`")
        else:
            norm_g["rubric"] = rub
        if g.get("reference"):
            norm_g["reference"] = g["reference"]

    if errs:
        raise ValueError(f"item {iid}: " + "; ".join(errs))

    norm = {"id": iid, "input": text.strip()}
    if method == "multiple_choice":
        norm["choices"] = item["choices"]
    norm["grading"] = norm_g
    norm["seed"] = seed
    if item.get("category"):
        norm["category"] = item["category"]
    if item.get("difficulty"):
        norm["difficulty"] = item["difficulty"]
    return norm, method


def build_readme(spec, records, methods_used, categories):
    name = spec["name"]
    task = spec.get("task_description", "")
    if not isinstance(task, str):
        fail("task_description must be a string")
    task = task.strip()
    readme = spec.get("readme", {})
    if not isinstance(readme, dict):
        fail("readme must be an object")
    for field in ("purpose", "how_to_run", "notes"):
        if field in readme and not isinstance(readme[field], str):
            fail(f"readme.{field} must be a string")
    n = len(records)
    seeds = sum(1 for r in records if r.get("seed"))
    purpose = readme.get("purpose") or task or "Evaluate a model/prompt/agent on this task."
    how_to_run = readme.get("how_to_run") or (
        f"For each line in `{name}.jsonl`, send the `input` field to the system under "
        "test, collect its output, then grade the output using that line's `grading` object."
    )

    lines = []
    lines.append(f"# {name} — evaluation dataset\n")
    if task:
        lines.append(f"**Task:** {task}\n")
    lines.append("## Purpose\n")
    lines.append(purpose + "\n")

    lines.append("## What's in here\n")
    lines.append(f"- `{name}.jsonl` — {n} examples, one JSON object per line.")
    lines.append(f"- {seeds} calibration/seed item(s) (`\"seed\": true`), "
                 "hand-labeled during creation to anchor the rest.")
    if categories:
        cats = ", ".join(f"{c} ({k})" for c, k in sorted(categories.items()))
        lines.append(f"- Categories: {cats}.")
    lines.append("")

    lines.append("## Record schema\n")
    lines.append("Each line has: `id`, `input` (the prompt sent to the model), an optional "
                 "`choices` array (multiple-choice only), a `grading` object, a `seed` flag, "
                 "and optional `category` / `difficulty` tags.\n")

    lines.append("## How to grade\n")
    lines.append(how_to_run + "\n")
    lines.append("Grading methods used in this dataset:\n")
    for m in sorted(methods_used):
        lines.append(f"- **{m}** — {METHOD_HOWTO[m]}")
    lines.append("")
    lines.append("Report overall pass rate; if `category` or `difficulty` tags are present, "
                 "also report pass rate per slice.\n")

    if readme.get("notes"):
        lines.append("## Notes\n")
        lines.append(readme["notes"] + "\n")

    lines.append("## Provenance\n")
    lines.append(f"Generated with the create-eval-dataset skill on {date.today().isoformat()}. "
                 "Seed items were curated and labeled by a human; the remainder were generated "
                 "to match those anchors.\n")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True, help="Path to the eval spec JSON file.")
    ap.add_argument("--out-dir", required=True,
                    help="Parent directory; the dataset goes into <out-dir>/<name>/.")
    ap.add_argument("--force", action="store_true", help="Overwrite existing dataset files.")
    args = ap.parse_args()

    if not os.path.isfile(args.spec):
        fail(f"spec file not found: {args.spec}")
    with open(args.spec, encoding="utf-8") as f:
        try:
            spec = json.load(f)
        except json.JSONDecodeError as e:
            fail(f"spec is not valid JSON: {e}")
    if not isinstance(spec, dict):
        fail(f"spec must be a JSON object, got {type(spec).__name__}")

    name = spec.get("name")
    if not name or not re.match(r"^[a-z0-9][a-z0-9._-]*$", str(name)):
        fail("spec.name is required and must be lowercase letters/digits/._- "
             "(e.g. 'sentiment-classification')")
    examples = spec.get("examples")
    if not isinstance(examples, list) or not examples:
        fail("spec.examples must be a non-empty list")

    default = spec.get("grading_default") or {}
    if not isinstance(default, dict):
        fail(f"grading_default must be an object, got {type(default).__name__}")

    # resolve grading, validate, dedupe ids
    seen_ids = set()
    records, methods_used = [], set()
    categories = {}
    for i, item in enumerate(examples):
        if not isinstance(item, dict):
            fail(f"item {i}: example must be an object, got {type(item).__name__}")
        item = dict(item)
        item["_grading"] = resolve_grading(item, default)
        try:
            norm, method = validate_item(i, item)
        except ValueError as e:
            fail(str(e))
        if str(norm["id"]) in seen_ids:  # 1 and "1" are the same id to a reader
            fail(f"duplicate id: {norm['id']}")
        seen_ids.add(str(norm["id"]))
        methods_used.add(method)
        if norm.get("category"):
            categories[norm["category"]] = categories.get(norm["category"], 0) + 1
        records.append(norm)

    readme_content = build_readme(spec, records, methods_used, categories)

    ds_dir = os.path.join(args.out_dir, name)
    jsonl_path = os.path.join(ds_dir, f"{name}.jsonl")
    readme_path = os.path.join(ds_dir, "README.md")
    existing = [p for p in (jsonl_path, readme_path) if os.path.exists(p)]
    if existing and not args.force:
        fail(f"refusing to overwrite {', '.join(existing)} (pick another name or pass --force)")
    os.makedirs(ds_dir, exist_ok=True)

    with open(jsonl_path, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    with open(readme_path, "w", encoding="utf-8") as f:
        f.write(readme_content)

    seeds = sum(1 for r in records if r.get("seed"))
    print("OK — dataset written.")
    print(f"  {jsonl_path}  ({len(records)} examples, {seeds} seed)")
    print(f"  {readme_path}")
    print(f"  grading methods: {', '.join(sorted(methods_used))}")
    if categories:
        print(f"  categories: {dict(sorted(categories.items()))}")


if __name__ == "__main__":
    main()
