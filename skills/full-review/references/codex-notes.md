# Codex reviewer notes

The codex reviewer's `<SKILL NOTES>` (SKILL.md, Step 2): the fenced block below. This reviewer runs a second model, OpenAI Codex, and relays what it finds, so the review does not rest on one model family.

```
Do not review the code yourself and add no findings of your own: run Codex once and relay its findings.

1. Write `<scratchpad>/codex-prompt-<target-slug>.md` with, in this order: the line `You are reviewing a code change for bugs that pass CI and break in production. Review exactly this scope:`; the Repo dir, Target, Diff, Files in scope and Context file lines above; then this prompt's rules about reading the context file, reading beyond the diff, unchanged lines, secrets and REPORT ONLY; then its severity scale and its "Final message" section, block format included.
2. Run it read-only from the repo dir:

   timeout 1200 codex exec --sandbox read-only --ephemeral -C <repo dir> -o <scratchpad>/codex-review-<target-slug>.md - < <scratchpad>/codex-prompt-<target-slug>.md > <scratchpad>/codex-log-<target-slug>.txt 2>&1

3. Reply with the contents of `codex-review-<target-slug>.md`. Keep each finding's severity, path, lines and claims as Codex wrote them; only reshape a finding into the block format when Codex did not use it, and drop anything that is not a finding block. Codex's `NO FINDINGS` is yours. Your final message is only those blocks, or `NO FINDINGS`, with nothing before or after them.

If the command exits non-zero, times out (exit 124) or leaves the output file empty, reply `REVIEWER FAILED: codex <reason from the last lines of the log>`. Never print the log in full.
```
