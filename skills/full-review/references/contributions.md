# Reviewer contributions

`scripts/contributions.py` saves one record per review and reports what each reviewer raised, shared or found alone.

## Record input

An example for SKILL.md's **Record the run**, with synthetic values:

```json
{"caller": "standalone", "phase": "initial", "route": "small-other",
 "reviewers": {"ocr": {"state": "skipped", "reason": "small-diff"}, "code-review": {"state": "ok"}, "security": {"state": "failed"},
   "context": {"state": "ok", "duration_s": 12.5}, "live": {"state": "note"}, "codex": {"state": "skipped", "reason": "not-logged-in"}},
 "verify_failed": false, "proof_check_failed": false, "second_look_failed": false, "semgrep": "unknown",
 "findings": [
   {"id": 2, "number": 1, "raised_by": ["code-review", "context"], "severity": "high", "bucket": "main", "verdict": "PROVEN", "regression": "yes"},
   {"id": 1, "number": null, "raised_by": ["context"], "severity": "low", "bucket": "dropped", "verdict": "REFUTED", "regression": "unknown"}]}
```

## Read the data

`contributions.py report` reads only the files you name (`--runs`, `--decisions` for a decision JSONL, or both) and prints counts. A synthetic example:

```bash
demo="$(mktemp -d)"
echo '{"reviewers": {"context": {"state": "ok"}}, "findings": [{"id": 1, "number": 1, "raised_by": ["context"], "severity": "high", "bucket": "main", "verdict": "PROVEN"}]}' |
  python3 -I ~/.claude/skills/full-review/scripts/contributions.py record --dir "$demo"
python3 -I ~/.claude/skills/full-review/scripts/contributions.py report --runs "$demo"/review-*.json
```

- Read the **Limits** at the end of the output together with the numbers.
- Records live in the scratchpad and expire with it. Nothing finds them or any log automatically.
- Running it on a real decision log, or sharing its output, needs the user's permission.
