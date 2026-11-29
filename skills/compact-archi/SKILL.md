---
name: compact-archi
description: Compact a specific ARCHI.md architecture-memory file that has grown too large, trimming bloat while preserving it as a clear, precise reference for AI coding agents. Use this whenever the user asks to shrink, trim, compress, clean up, or reduce the size/token-count of an ARCHI.md or ARCHITECTURE.md file, or says such a file has gotten "too big," "bloated," or "eats too much context." Never compact silently — removals must be confirmed with the user.
argument-hint: "<path to ARCHI.md>"
---

# Compact ARCHI.md

You are compacting **a specific ARCHI.md file** — reducing its size while keeping it a clear, precise, decision-grade architecture memory for AI agents. This is not a generic "shorten this doc" task: the size target is the one stamped in the file's header (`Target: lean` ~5-8k, `standard` ~10-15k, `thorough` up to ~20k; no stamp = standard), hard ceiling ~20k (~10k for lean). But size is a means, not the goal — the point is to cut bloat without cutting the information an agent actually needs.

**Golden rule: never *remove* content without confirming with the user first, preferably via a multiple-choice question.** Removing the wrong thing silently is worse than leaving the file too long. *Compressions* (same information, tighter form) may be batch-approved if the user opts into that in Step 1 — removals and stale-content deletions always get an individual confirmation.

---

## Step 0: Locate the File and Set Up a Safety Net

- Use the path the user gave. If they didn't give one and there's exactly one `ARCHI.md` (or `ARCHITECTURE.md`) in the repo, use it.
- If there are multiple candidates (e.g. one per package in a monorepo), ask:
  - **Question**: "I found multiple architecture files. Which one should I compact?"
  - **Options**: list the paths found, plus "All of them, one at a time"

Read the file in full before doing anything else.

**Before any edit, make sure the original is recoverable** — Step 4 offers the user a "revert" option, and it must actually work:
- If the file is tracked in git with no uncommitted changes, git is the safety net; note the current state (`git status`, and the file's HEAD version) so you can restore it.
- Otherwise, copy the original somewhere out of the way (e.g. `/tmp/<path-slug>.pre-compact.md`, where `<path-slug>` is the file's repo-relative path with `/` replaced by `-`, so compacting several files doesn't overwrite one backup with another — not next to the original, where it could get committed by accident).

## Step 1: Measure Current State

Run the bundled estimator. It lives in this skill's base directory (shown when the skill loads), not the repo. It reads the size target from the header and reports the status against it:

```bash
bash "${CLAUDE_SKILL_DIR}/scripts/count_tokens.sh" <path/to/ARCHI.md>
```

(If the script isn't available in this environment, estimate via `wc -c <file>` divided by 4.)

Then read the whole file closely and identify **bloat candidates** — do not just count tokens, actually assess content quality:

- Verbose prose where a table or terse bullet would carry the same information
- Redundant information repeated across multiple sections
- Implementation-level detail that belongs in code comments, not an architecture overview (e.g. line-by-line function walkthroughs)
- Overly exhaustive file/directory listings (every file, rather than the meaningful structure)
- Excessive or repetitive examples illustrating the same point
- **Stale content**: sections describing things that no longer match the current codebase (check a few claims against the actual repo if you have access to it — don't assume everything is still accurate just because it's written down)
- Sections that were never useful in the first place (generic boilerplate that doesn't describe *this* project specifically)

Report your assessment before touching anything, and let the user pick how hands-on they want the review to be:

- **Question**: "`ARCHI.md` is at ~[X] tokens (target [range from the estimator]). Main bloat sources I found: [top 3-5, one line each]. How do you want to proceed?"
- **Options**: "Walk me through every change", "Batch-apply your compressions; only ask me about removals and stale content", "Leave the file as-is"

If the file is already within the healthy range, say so and ask before doing anything:

- **Question**: "`ARCHI.md` is at ~[X] tokens — already within the healthy range. Compact anyway, or leave it?"
- **Options**: "Compact anyway (I still want it tighter/cleaner)", "Leave it as-is"

Stop here if the answer is "leave it."

---

## Step 2: Decide What to Cut — With the User

Go through the bloat candidates from Step 1 and get a decision on each before editing (skipping the per-item question only for compressions, and only if the user chose batch mode in Step 1). Batch related items into a single multiple-choice prompt where reasonable (max ~3 questions per prompt), but **don't bundle unrelated sections into one vague "ok to compact everything?" question** — the user should know what's actually being cut.

For each candidate, present enough context to judge it (section name + a one-line description of what would change), then ask:

- **Question**: "Section '[X]': [what's proposed — e.g. 'condense 3 paragraphs of prose into a 5-row table', or 'remove — this describes the old auth system, which the code shows was replaced']. What should I do?"
- **Options**: "Compress it (keep the info, tighter form)", "Remove it entirely", "Keep as-is"

Useful compaction strategies to propose, in rough priority order:
1. **Prose → table/bullets** for anything enumerable (dependencies, config vars, endpoints, commands)
2. **Merge duplicated content** that appears in more than one section into a single authoritative spot, with the others cross-referencing it
3. **Drop stale/outdated material** — confirm with the user rather than assuming it's safe to delete, since they may know context you don't
4. **Trim examples** to the single clearest one per point, unless the user wants more
5. **Collapse exhaustive file listings** into the structurally meaningful subset, with a note like "(other files follow the same pattern)"
6. **Reduce section-level detail** for parts of the codebase that are stable/simple, while preserving full detail for the genuinely complex or easy-to-get-wrong parts — ask the user which areas are which if it's not obvious from the code

**Some content is load-bearing for agents and must survive compaction.** Even if these seem verbose, compress them rather than removing them, and only remove them if the user explicitly says to:
- Build/lint/test commands
- Entry points and boot/bootstrap sequence
- Anything flagged in the doc as a hard convention or rule an agent must follow
- The most recent, load-bearing architectural decisions

---

## Step 3: Apply Approved Changes

Edit the file according to the decisions gathered in Step 2 only. Keep the document's existing section structure and heading levels intact unless the user approved removing/merging a whole section. If the document has framing sections like "How to Read This Document" or a closing "Summary & Key Architectural Decisions," preserve them — tighten if needed, but don't drop them.

After editing, re-run the estimator and re-read the result to sanity check that:
- Nothing load-bearing was accidentally lost
- The document still reads coherently — no dangling references or intra-doc links pointing at a section you just removed
- Formatting stayed clean (tables render, headings are consistent)

---

## Step 4: Final Confirmation

Present a before/after summary:

- Token count before → after
- What was compressed vs. removed (short bullet list)
- Anything you flagged as stale that the user chose to keep, so they're aware it's still there

Then ask:

- **Question**: "Here's the compacted ARCHI.md. How does this look?"
- **Options**: "Looks good — keep it", "A few more changes needed", "Revert — go back to the original"

Loop until approved or reverted. On "revert," restore the original from the Step 0 safety net (git or the backup copy). Once approved, clean up any `/tmp` backup you made.

---

## Notes

- This skill only touches the one ARCHI.md file specified — it doesn't regenerate content or add new sections (that's `create-archi`'s job). If during review you notice the file is missing something an agent would need, flag it to the user as a suggestion rather than adding it yourself.
- If the codebase has changed significantly since the file was last written, it's fine to recommend running `create-archi` again instead of just compacting stale content — say so if that seems like the better fit.
