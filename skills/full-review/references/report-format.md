# Report format

The report written in SKILL.md, Step 3.6.

````
# Full review: <target>

**Repo dir:** <path>   (the worktree, if one was created; fixes go here)
**Run:** <run_id> | not recorded (<reason>)   (SKILL.md, Record the run; this local report only, never in PR text)
**Reviewers:** ocr ✓ · code-review ✓ · security ✗ (<reason>) · context ✓ · live ✓ · codex ✓ | – (<reason>) · verify ✓ · proof check ✓
**Summary:** <one sentence verdict, e.g. "One security issue must be fixed before merging; the rest is cleanup.">
**Verdict:** approve | comment (#2, #5) | request changes (blocking: #1, #4)   (always give exactly one. blocking = must be fixed before merge: every critical and high in the main list, plus any main-list finding that breaks the stated intent. Low and nit proofs were not re-checked, so before a low or nit finding blocks for breaking the intent, re-run its `run.sh` and read its check; if it does not hold, move the finding to Unverified. Unverified findings are never blocking; list unverified critical/high as `needs reproduction: #n`. **request changes** if anything is blocking; **comment** if nothing blocks but there are medium findings worth discussing, or a reviewer, verifier or live check failed so the review is incomplete; **approve** only when the main list has nothing above low/nit, the Unverified section has nothing above low, and every reviewer finished; an optional reviewer marked `– (<reason>)` counts as finished and only `✗` makes the review incomplete)
**Live:** ✓ <behavior> via <entry point> · ✓ ... · ✗ <behavior> (<reason>) · ✗ ...   (only behaviors that don't belong to a finding)
**Merge danger:** one-way | two-way door (<what a revert cannot undo: rewritten data, sent messages, migrations>) · blast radius: <who or what breaks if it is wrong>
**Leftovers:** <paths the live tester could not clean up; don't commit these>   (omit if none)

| Severity | Count |
|----------|-------|
| critical | 0 |
| high | 1 |
| ... | |

<N> findings (<M> merged duplicates) · <P> proven by a failing run · <U> unverified · <D> dropped by verification

---

### 1. HIGH · src/auth.ts:42-48 · security · Session token logged in plain text
**Raised by:** security, code-review
**Live:** reproduced: `curl -s localhost:3000/login -d ...` → token printed in server.log
**Verified:** reproduced live, re-run: token printed in server.log (proof: <scratchpad>/full-review-verify/1/run.sh)
**Problem:** ...
**Impact:** ...
**Fix:**
```diff
- ...
+ ...
```

### 2. ...

---

## Not caused by this change

Proven, but the same proof fails the same way at the base, so the change did not cause them. Never blocking; each is written so it can become a ticket.

### 7. MEDIUM · ...
**Verified:** proven at head and at base: <both results> (proof: <path>)

---

## Unverified

No reproduction could be built for these, so they are not facts yet. Each says what a human must run to settle it. Critical and high come first. Reproduce before fixing.

### 9. LOW · ...

---

## Dropped by verification

- MEDIUM · src/x.ts:10 · <title> (raised by <reviewer>): <verifier's evidence>
- semgrep · src/db.py:88 · python.lang.security.audit.formatted-sql-query: <security reviewer's reason>
````

Leave out the Not caused by this change, Unverified and Dropped sections when they are empty.

If no reviewer found anything, still print the **Run**, **Reviewers**, **Verdict** and **Live** lines, then say `No findings.` Add `Ship it.` only when every reviewer finished (optional `– (<reason>)` entries allowed, no `✗`) and the **Live** line has no ✗.

An example input for SKILL.md's **Record the run**, with synthetic values:

```json
{"caller": "standalone", "phase": "initial", "route": "small-other",
 "reviewers": {"ocr": {"state": "skipped", "reason": "small-diff"}, "code-review": {"state": "ok"}, "security": {"state": "failed"},
   "context": {"state": "ok", "duration_s": 12.5}, "live": {"state": "note"}, "codex": {"state": "skipped", "reason": "not-logged-in"}},
 "verify_failed": false, "proof_check_failed": false, "second_look_failed": false, "semgrep": "unknown",
 "findings": [
   {"id": 2, "number": 1, "raised_by": ["code-review", "context"], "severity": "high", "bucket": "main", "verdict": "PROVEN", "regression": "yes"},
   {"id": 1, "number": null, "raised_by": ["context"], "severity": "low", "bucket": "dropped", "verdict": "REFUTED", "regression": "unknown"}]}
```
