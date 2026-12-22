---
name: retro
description: "Conduct a retrospective on a coding session."
disable-model-invocation: true
---

# Retro

The user has asked for a **retrospective**. You are suggesting improvements to the coding agent's **environment** to improve future runs.

## Steps

1. Read the primary sources for the session the user specifies. This may mean searching through session logs on this machine. If the user doesn't specify a session, default to the current one.

2. Look for candidates for improvement in these categories.

- **Navigation**: how easy was it for the agent to find the right files? Are there hidden dependencies between files? Would a **navigation pointer** make it easier? _Use when_ the session took a long time to find a piece of information.
- **Automated checks**: are there automated checks that could catch errors the agent made? Linting, typing, tests, filesystem linters? Read the repo's own check command first (its `package.json`/`pyproject.toml`/build-tool `lint`/`check` scripts, its CI workflow), so a check that already exists but sits unwired or silently broken is the finding, not a reinvention. A repo with no **guardrail** (no pre-commit hook and no CI job running its lint/typecheck/test command) is itself a finding: an un-linted repo is a standing missed opportunity, not a neutral default. _Use when_ the agent made a mistake an automated check could have caught, or the repo has no guardrail at all.
- **Coding standards**: should the **reviewer agent** be given a new rule to enforce? Should an existing rule be removed or clarified? Classify the violation first: a **mechanical** one (a fixed syntactic pattern, a banned API, an import shape, a file-location rule) gets a deterministic check, full stop—follow `/correct`'s ladder (architecture → types → lint whose message names the fix → behavior test, or a pre-commit/CI/Claude hook), whichever the repo's language and existing guardrail make cheapest. Default to building the check over writing the rule. Reserve review standards (`REVIEW.md`, repo `CODING_STANDARDS.md`/`.agents/rules`, or review skills) for genuine **judgement calls** (cross-file consistency, "matches the surrounding style," anything no guardrail could ever substitute for). _Use when_ the reviewer agent failed to catch a mistake.
- **Global AGENTS.md**: are there any steering instructions that should be moved to `REVIEW.md` / repo review standards, or replaced with automated checks instead? _Use when_ `AGENTS.md` / `CLAUDE.md` is particularly large—in the repo OR in `~/code/dot-agents/instructions/AGENTS.md`.
- **Tool economy**: did the agent make expensive tool calls that could be streamlined? Is there any custom tooling (CLIs, MCPs) that is particularly token-inefficient? _Use when_ the agent made an expensive tool call.
- **No-ops**: look for instructions in steering files that don't modify the agent's behavior. Delete the whole sentence rather than trimming words. _Use when_ the steering files are large and unwieldy.
- **Information access**: look for opportunities to increase the agent's access to information. Teeing dev server logs, readonly access to third-party services, or adding a project `verify-*` skill. _Use when_ a crucial piece of information was not available to the agent.

3. Present these candidates to the user, in order of severity, and ask which ones to apply. For repo guardrails and repeated-mistake checks, read `~/.claude/skills/correct/SKILL.md` and follow it, so each new check is proved against a real failure.

## Reference

### Implementation vs Review

Remember that all work goes through two stages: implementation and review. The implementation agent has the most **context pressure**. They are responsible for exploration, writing code, and debugging failures.

The review agent has the least context pressure - it receives a diff, so no exploration needed. It often does not need to write code or debug.

This means that the review agent should be responsible for imposing coding standards, not the implementation agent.

### Files

You have access to several files across the repo and local setup:

- `CLAUDE.md`/`AGENTS.md` (repo, or global `~/code/dot-agents/instructions/AGENTS.md`): pushed into the context window of every agent session. Use sparingly—mainly for **navigation pointers** and cross-cutting rules that cannot be enforced mechanically. Don't cache facts the agent can read directly from the repo (`package.json`, `pyproject.toml`, `--help`), and prefer positive instructions over prohibitions.
- `REVIEW.md` (global `~/code/dot-agents/instructions/REVIEW.md`, read before reviewing) and repo review standards (`CODING_STANDARDS.md`, `CONTRIBUTING.md`, `.agents/rules`—read by `/full-review`'s context reviewer): read during review, not implementation. Put judgement-call coding standards here, and add **navigation pointers** to docs folders if a standards file gets long.
- Automated checks and hooks: mechanical rules belong in the repo's architecture, types, linter, pre-commit hook, or CI (via `/correct`), or in `~/.claude/hooks/` for global tool/workflow guardrails—not in prose.
- Docs: use docs as reference files, pointed to by other files. Look for existing docs before writing new ones.
- Skills (`~/code/dot-agents/skills/`): use skills for on-demand procedures or user-invoked commands (`disable-model-invocation: true` keeps them out of ambient context). Keep descriptions sharp with clear trigger branches; after editing `~/code/dot-agents/`, run `~/code/dot-agents/sync.sh`.
