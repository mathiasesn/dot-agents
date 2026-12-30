# Reviewer contributions

`scripts/contributions.py` saves one record per review and reports what each reviewer raised, shared or found alone.

## Record input

The fields for SKILL.md's **Record the run** ("Step 2" and **Reviewers** are that file's too):

- `run_id`: leave it out. When you resume a review that already has one, pass the same one.
- `caller`: `standalone` (the user ran `/full-review`), `ship`, `review-pr`, `address`, `orchestrate`, else `other`.
- `phase`: `initial` (first review of the change), `follow-up` (a later review after new commits), `fix` (a review of this session's fixes), else `unknown`.
- `round`: the caller's round number; leave it out if there is none.
- `route`: `caller-selected` when a caller named the reviewers, else the Step 2 table row: `small-docs` (first), `small-other` (second), `full` (third); `unknown` when the line count was 0 or failed.
- `reviewers`: one entry per key (`ocr`, `code-review`, `security`, `context`, `live`, `codex`), from what the workflow returned **and** what Step 2 left out.
  - Launched: `state` is its `status` (`ok`, `note`, `failed`); in the fallback, judge the reply the same way. No result for it: `launched`.
  - Left out: `"state": "skipped"` and a `reason`: `small-diff`, `untrusted-pr`, `fix-round`, `replayed-start`, `not-installed`, `not-logged-in`, `caller-left-out` or `other`.
  - `duration_s`, `cost_usd`: only when you observed them for that reviewer alone; never split a total or estimate.
  - `model`, `effort` (`low`, `medium`, `high`, `xhigh` or `max`): launched reviewers only, copied from the workflow's `reviewerModels` (in the fallback, from what you passed to the Agent call). Never guess them; leave them out when you don't know.
- `verify_failed`, `proof_check_failed`, `second_look_failed`: the workflow's `verifyFailed`, `proofCheckFailed`, `secondLookFailed` (fallback: true where **Reviewers** shows that ✗).
- `semgrep`: from `semgrepFailed`: `failed` when it names an error, `skipped` when it says Semgrep was skipped or `security` was left out, `ok` when `security` finished and it is empty, else `unknown`. Suppressed Semgrep hits are not findings here.
- `findings`: every merged finding, dropped ones included. `id`: its `n` (fallback: its verifier number). `number`: its number in the report, `null` for dropped. `raised_by`: its `raisedBy` as reviewer keys (any other name: `unknown`). `severity`, `bucket`, `verdict`, `regression`: the final values (`regression` is `unknown` if you have none, `verdict` is `UNVERIFIED` when the verifier failed).

An example with synthetic values:

```json
{"caller": "standalone", "phase": "initial", "route": "small-other",
 "reviewers": {"ocr": {"state": "skipped", "reason": "small-diff"}, "code-review": {"state": "ok", "model": "sonnet", "effort": "high"}, "security": {"state": "failed", "model": "sonnet", "effort": "high"},
   "context": {"state": "ok", "model": "opus", "effort": "medium", "duration_s": 12.5}, "live": {"state": "note", "model": "sonnet", "effort": "high"}, "codex": {"state": "skipped", "reason": "not-logged-in"}},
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
- **By reviewer model and effort** splits the counts by model and effort; `unknown` means not recorded. It is not a like-for-like comparison:
  - `live` runs on Opus only for web UI diffs and live checks that drive a browser, and on Sonnet for the rest, so its rows cover different kinds of change.
  - `opus` and `sonnet` are the names we asked for, not the version that ran. After a model upgrade, report on the old and new run files separately.
  - `codex` shows the agent that relays the findings, not the Codex model that made them.
- Records live in the scratchpad and expire with it. Nothing finds them or any log automatically.
- Running it on a real decision log, or sharing its output, needs the user's permission.
