---
name: create-archi
description: Research a project's codebase and generate ARCHI.md, a persistent, tool-agnostic architecture memory file (similar in spirit to CLAUDE.md or AGENTS.md, but agent-agnostic) that lets any AI coding agent understand the project's structure, stack, and conventions in one read instead of re-exploring from scratch every session. Use when the user asks for an ARCHI.md, an architecture doc, or "agent memory" for a project. Not for CLAUDE.md (that's /init) or for researching a task (research-codebase).
argument-hint: "[path to project] (defaults to the current repo if omitted)"
---

# Create ARCHI.md

You are generating **ARCHI.md** — a curated, precise architecture-memory document that any AI agent (this session or a future one) can read once and understand the project's shape, stack, and conventions without globbing, grepping, or guessing.

ARCHI.md is not a full codebase dump. It is a **concise, structured, decision-grade reference**: detailed enough to eliminate hallucination and re-exploration, short enough to stay cheap to read every session (target set by the detail level chosen in Step 3, ~10–15k tokens by default, hard ceiling ~20k — see "Estimating size" in Step 4).

**Golden rule: never present a guess as a fact.** When a *fact about the codebase* or a *materially scope-shaping decision* is uncertain, ask the user — with a multiple-choice question whenever the options are enumerable. But don't burden the user with confirmations of the obvious: if exploration gives you a confident answer, state it and move on (the review gate in Step 5 is their chance to correct you). **Batch questions**: aim for at most two question rounds before the draft — one after exploration (Step 3), one at the review gate (Step 5).

---

## Step 0: Identify the Target

- If the user gave a path/repo name, use it.
- If not, and there is exactly one obvious project in the working directory, use it silently.
- If there are multiple candidates (e.g. a monorepo with several packages, an ambiguous working directory), **ask which one**, listing the candidates you found.

Default output location is `docs/ARCHI.md` at the project root (create `docs/` if needed). Don't ask about the location unless something makes the default questionable. If `docs/ARCHI.md` already exists, you must ask before touching it:

- **Question**: "`docs/ARCHI.md` already exists. How should I proceed?"
- **Options**: "Overwrite with a fresh regeneration", "Merge — keep existing content, add missing sections", "Cancel"

**Merge** means: keep every existing section whose claims still match the code, rewrite the ones that are stale (list them at the review gate), add missing sections, and keep the existing header's `Target:` unless the user picks a new detail level. If the merged file would exceed the target, say so at the review gate and offer **compact-archi** rather than cutting old content yourself.

---

## Step 1: Codebase Exploration

Actually inspect the repository — read files, don't infer from the project name. But explore **efficiently**; don't read the whole source tree:

1. **Orient cheaply first**: depth-limited directory listing (e.g. `tree -L 3 -I 'node_modules|target|dist|.git'` or equivalent), then the README.
2. **Manifests and configs before source**: package/build manifests, lockfile names (not contents), CI config, `Dockerfile`, tool configs (linter, formatter, test runner). These answer most stack/tooling questions without opening source files.
3. **Read source selectively**: entry points, one or two representative files per major directory to confirm conventions, anything a manifest points at. Skip generated code, vendored deps, and assets.
4. **Use git for signal** (if it's a repo): latest tag for version; `git log --oneline -20` and recently-touched paths to see where active development happens; record the current commit hash — you'll stamp it into ARCHI.md.

**Check for existing agent-memory and docs files** — `CLAUDE.md`, `AGENTS.md`, `.cursorrules`/`.cursor/rules`, `.github/copilot-instructions.md`, `CONTRIBUTING.md`, ADRs. ARCHI.md must not contradict them. If one already covers substantial architecture content, note the overlap and raise it in Step 3 (options might include: ARCHI.md becomes the source of truth and the other file links to it; or ARCHI.md stays complementary and defers to it).

**Gather concretely** (read the actual files, don't paraphrase from memory):
- Current version (manifest, `version.h`, `__version__`, or latest git tag; if truly none, note "unversioned" — don't invent one)
- Language(s) and their versions/toolchains
- Build system and exact build/lint/test/typecheck commands, **copied verbatim** from scripts/CI config. Where cheap and safe, verify them: confirm the referenced script names exist, or run a harmless form (`--help`, `--dry-run`, `--list`). Never run commands with side effects (deploy, publish, migrate) to "verify" them. If a command in CI looks stale or contradicts the manifest, flag it — don't pick one silently.
- Key dependencies and what each is actually used for (not just "it's in package.json")
- Directory structure and the organizing principle behind it
- Entry points (main files, boot sequence, app bootstrap)
- Configuration approach (env vars, config files, compile-time flags)
- Testing framework, conventions, and how tests are run

If exploration turns up **genuinely conflicting signals** (two competing build tools, an undocumented custom framework, unclear canonical entry point), collect these as questions for Step 3 — don't guess, and don't interrupt exploration to ask them one at a time.

---

## Step 2: Project Type Classification

Classify using the type table in `references/project-types.md` (in this skill's base directory).

- If exactly one type clearly fits, **don't ask** — state the classification as part of the Step 3 message so the user can object there.
- If multiple types plausibly fit (a CLI that's also a library, a full-stack monorepo), include a classification question in the Step 3 batch.

---

## Step 3: One Batched Decision Round

Now send the user a **single message** that (a) briefly summarizes what you found — stack, type classification, anything surprising — and (b) asks every open question at once, multiple-choice where possible. Include only the questions that actually apply:

1. **Anything unresolved from Steps 0–2** — conflicting signals, ambiguous classification, overlap with an existing CLAUDE.md/AGENTS.md.
2. **Detail level** — "How much detail should ARCHI.md carry?"
   - Options: "Lean (bare essentials, ~5-8k tokens)", "Standard (recommended, ~10-15k tokens)", "Thorough (complex system, up to ~20k tokens)"
3. **Scope** (monorepo/multi-package only) — "Should ARCHI.md cover the whole monorepo, or one package/app?"
   - Options: "Whole monorepo (one shared file)", "This package/app only", "One file per package + a top-level index" (note: this last option means creating multiple files — confirm the paths as part of this question)
4. **Audience emphasis** — "Who will lean on this file most?"
   - Options: "AI coding agents only (terse, structural)", "Both agents and new human contributors (a bit more narrative)"
5. **Custom sections** — if the codebase warrants sections beyond the standard template (e.g. Caching Layer, Plugin/Extension System, Multi-tenancy, Feature Flags, Migration System, Real-time/WebSocket layer, Offline Support), propose each with a one-line reason. Don't add them silently, but also don't ask about sections that are obviously required by the confirmed project type.

If the user's original request already answered any of these ("give me a lean doc for just the backend package"), don't re-ask — state the assumption and move on. If nothing at all is open (small unambiguous project, clear instructions), it's fine to skip this round entirely and go straight to drafting.

---

## Step 4: Write ARCHI.md

### Header metadata (always, first lines of the file)

```markdown
# [Project Name] Architecture Documentation

> Generated: [date] · Commit: [short hash, or "n/a — not a git repo"] · Version: [project version] · Target: [lean|standard|thorough] (~[range] tokens)
> Re-read this file at the start of any session touching this codebase. Update it when the architecture changes (new major dependency, restructured layer, changed convention).
```

This stamp is what lets a future agent judge staleness at a glance — don't omit it. `Target:` is the detail level from Step 3 (standard if not asked); compact-archi reads it to know what size to aim for.

### Universal sections (always include)

```markdown
## 1. How to Read This Document
[Who this is for, how it's organized, when to come back and update it]

## 2. Overview
[What the project does, in plain terms; high-level architecture in a few sentences]

## 3. Technology Stack
[Languages + versions, frameworks, key libraries and what each is for]

## 4. Project Structure
[Annotated directory tree — only directories that matter, with a one-line purpose each]

## 5. Core Architecture Principles
[The 3-6 design principles actually governing this codebase — not generic best practices]

## 6. Build System & Toolchain
[Exact build/lint/typecheck/test commands, verbatim from the repo; note any you could not verify]

## 7. Configuration
[Env vars, config files, compile-time flags — what they control, where they live]
```

### Type-specific sections

Add the sections matching the confirmed project type, from `references/project-types.md`. Adapt names/content to what's actually in the codebase; don't fill in generic placeholders.

Plus any custom sections approved in Step 3.

### Writing standard — this is what makes it "precise memory," not prose

- **Be concrete, not descriptive.** Write "Auth uses JWT access tokens (15 min TTL) + refresh tokens in an httpOnly cookie, validated in `middleware/auth.ts`" — not "the app has an authentication system."
- **Name real files, directories, and commands.** Every claim should be traceable back to something you actually read.
- **State conventions as rules an agent should follow**, e.g. "New API routes go in `src/routes/`, one file per resource, and must register in `src/routes/index.ts`."
- **Skip anything a reader can get from the code itself in one glance** (e.g. don't restate obvious language syntax).
- **Never invent facts.** If something is unclear or inconsistent, say so explicitly in the doc ("Two different date-formatting approaches are used; no single convention has been established") rather than presenting a guess as settled.
- End with a short **Summary & Key Architectural Decisions** section (bullet list, not prose) — the 5-10 things an agent absolutely must not violate.

### Estimating size

You can't count tokens by feel — measure. Write the draft to a scratch file and run compact-archi's estimator, which applies the chars ÷ 4 rule against the header's `Target:` (`bash scripts/count_tokens.sh <draft>` from the compact-archi skill directory; if that skill isn't installed, use `wc -m` ÷ 4). If over the target from Step 3, cut lowest-value content (verbose narrative, restated code) rather than deleting whole sections.

---

## Step 5: Review Gate — Do Not Skip

Write the draft to a scratch location first (e.g. `/tmp/ARCHI.draft.md` or the tool's scratch dir) — **do not write to the final path yet**. Don't paste the whole draft into chat; instead present:

1. The draft file (via whatever file-presentation mechanism the environment has, or its path)
2. Detected project type and why
3. Sections included, flagging custom ones
4. Anything noted as ambiguous/unresolved *in the doc itself*
5. Measured approximate token count

Then ask:

- **Question**: "Please review the draft ARCHI.md. How should I proceed?"
- **Options**: "Approved — save it", "Request changes (I'll specify)", "Add more sections"

Loop until approved. **The task is not done until the user has explicitly approved.**

---

## Step 6: Save, Wire Up Discovery, Report

1. **Save** the approved file to the confirmed path (default `docs/ARCHI.md`).
2. **Make it discoverable.** A memory file no agent finds is dead weight. If the project has a `CLAUDE.md`, `AGENTS.md`, or similar agent-instructions file, **offer** (don't do it unasked) to add one line to it: "Read `docs/ARCHI.md` before making changes — it is the architecture source of truth." If no such file exists, suggest adding the same line near the top of the README's development section. Only edit these files with the user's yes.
3. **Report**: final path(s); measured approximate token count; and a one-line reminder that ARCHI.md should be re-read at the start of future sessions and updated whenever the architecture changes. If a companion **compact-archi** skill is installed in this environment, point to it for when the file grows past the ceiling; if it isn't, just note that the file should be pruned when it exceeds ~20k tokens.

Beyond ARCHI.md itself, the one-line discovery pointer (with permission), and the multi-file monorepo layout if that scope was chosen in Step 3 — **create no other files** (no changelogs, no plans). This skill's job is architecture memory alone.
