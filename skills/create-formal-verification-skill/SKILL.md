---
name: create-formal-verification-skill
description: "Generates a project-local skill that checks one property with a model checker, verifier, proof or property tests. Use for races, retries, state machines or parsers that tests rarely cover."
metadata:
  author: mathias
  tags: [verification, model-checking, concurrency, testing]
argument-hint: "[area or bug to start from]"
disable-model-invocation: true
---

# Create a formal verification skill

A test checks the cases someone thought to write. Formal verification checks every case in a stated scope: every order of steps in a model, every input up to a bound, or every input. Find the part of the repo where that matters most, verify **one** property of it, and leave a project-local skill that lets the next agent check a change against that property.

That agent reads the skill cold, mid-change. The user must be able to trust the result without learning the verification language.

## Rules for the whole run

- **Do not change product code** unless the user asks.
- **Findings stay findings.** When the current code breaks the property, report it. Never weaken the property or the model until it passes.
- **Never print or store secret values**, and never run the real code against production or shared services.
- **Do not commit or push unless asked.**

## 1. Choose the target from the code

Answer from the codebase, and ask the user only what you cannot observe. If the user named an area or a bug, start there.

A good target is a promise the code makes, where a break harms users and tests rarely reach the case that breaks it: two workers holding one lease, a retry that overlaps the first attempt, a write after a lock expired. Choose the strongest such target, not the easiest to verify. If nothing qualifies, say so and stop: a few ordinary tests are then the better buy.

If a project skill already checks this property, extend it instead of adding a second one.

## 2. Let the question choose the tool

| Question | Usually suits |
| --- | --- |
| Can events happen in a bad order? | A model checker over a small model of the design. TLA+ with TLC is the default, in any language |
| Does this code behave for every input (overflow, memory safety, a data-structure invariant)? | A verifier that runs on the code itself, such as Kani, CBMC or CrossHair, or Dafny for code written in Dafny |
| No verifier runs on this language | Property tests on the real code with generated inputs, not a hand-written model of the function. Say that this is testing, not proof |
| Must it hold at every size, where a bound is not enough? | A proof assistant |

No output from CrossHair is not proof: count it as testing unless `--report_all` says `Confirmed over all paths.`

Prefer a tool that is already on the machine, or a pinned one-off that leaves the repo's manifest and lockfile alone. Get it from its official source and record the version. Ask before a system-wide install. Tell the user why you chose it.

## 3. Verify the property

- **True to the code.** Every part of the model or proof points to a `path:line` a reviewer can open. One indivisible step in the verification is one indivisible step in the code: a read followed by a write is two steps unless a lock or a transaction makes it one. Check what the database or library really guarantees instead of assuming. Names come from this repo.
- **Able to fail.** Show the property failing on a broken variant, such as a removed check or a reordered step. Also confirm that the model does something: the interesting states are reached, not ruled out by a constraint.
- **Real counterexamples.** First list the databases and services the code connects to, defaults and env files included, and point each at a local instance or a stub. Then replay each counterexample against the real code, step by step, as a test or script. If a step can't happen in the code, the model is wrong: fix it and say what was wrong.
- **Every cause.** A checker may stop at the first counterexample. After each one, remove its cause in a scratch copy (of the model, or of the code for a tool that runs on the code) and rerun until it passes. Report every cause found.
- **Honest about scope.** State the bounds, the assumptions and what is left out. A pass covers the model or the bound, not the whole system.
- **Cheap to rerun.** One command, a pinned tool version, and a run short enough to use on every relevant change. Send the tool's working files to a temp dir, never the repo (for TLC, `-metadir <dir>`; 1.8.0 and later also need `-noGenerateSpecTE`).

## 4. Write the skill

Write it to `.agents/skills/formal-<area>/`, with the model, proof or tests, any config and the run script inside. Don't name it `verify-*`: other skills expect that name to launch the app. Link it for Claude Code from the repo root:

```bash
p=.claude/skills/<name>
[ -e "$p" ] && [ ! -L "$p" ] || { mkdir -p .claude/skills && ln -sfn ../../.agents/skills/<name> "$p"; }
[ "$p" -ef .agents/skills/<name> ] || echo "$p does not lead to the new skill"
```

The command replaces an old link but leaves a real folder alone. If it prints a line, either that real folder holds an older version of this skill, so update the skill there instead, or `.claude/skills` leads to another folder: remove the link the command just made there and tell the user that Claude Code won't load the skill.

If git ignores either path (`git check-ignore -v <path>`), tell the user that it will not reach their team. If `.claude` or `.claude/skills` is a link, git can't look behind it: check that link instead.

If the repo already keeps its skills somewhere else, follow that. The skill needs frontmatter with `name` and a `description` that names the area and says when to use it, or it never registers. Use the repo's real commands, paths and nouns, and leave no placeholders. Sections:

- **Property:** the property and the harm of breaking it, one plain sentence each.
- **Covers:** the files and functions each check describes, and the **sync commit**: the commit where you last confirmed that. Prefer a commit already on the main branch when the covered code is the same there, because a squash merge drops branch commits. If the covered code is uncommitted, say so instead of naming a commit. If the property protects shared state (a table, fields, a lock, a file), name it and give a search for every place that writes it, new files included (such as `git grep --untracked -n <pattern>`), with the expected hits by file and function. A change that touches the covered code or adds a writer needs the check.
- **Run:** first `git diff <sync commit> -- <covered files>`, which also shows uncommitted edits, and the search for writers. If the covered code changed, on purpose or not, or the search finds a new writer, follow **Changing it** before a pass counts: a model never reads the code. If there is no sync commit, or `git cat-file -e <sync commit>` fails, compare all the covered code with the model, proof or tests instead. Then the one command, the prerequisites, how long it takes, what a pass and a fail look like, and the rule never to run the real code against production or shared services.
- **Reading a failure:** how to tell a real bug from a modeling error, by replaying the counterexample against the code. List the known counterexamples that are not fixed yet, and how to check for new ones behind them, such as a switch in the model that turns each known cause off.
- **Changing it:** how to update the model, proof or property tests to match changed code. Move the sync commit only after confirming that they describe the new code.
- **Limits:** bounds, assumptions and what is not covered.

## 5. Prove it before handing over

Follow the generated skill once, as the next agent would. Work in a scratch copy of the repo. If the check already fails there, first fix each finding in the copy, in the code and the model, until it passes. Any change that restores the property will do; it is not a proposed fix. Then break the property in the copy's code, update the model, proof or tests as **Changing it** says, and run the check: it must go red, and the counterexample must go through the step you broke.

Then run it on the untouched repo and confirm that it is back where it started: passing, or failing only on the findings you will report. The check must leave nothing new in `git status` beyond the skill and its link. If the check misses the break, or a step does not run, fix the skill or the model, not the scratch change.

## 6. Hand over

Tell the user, in plain words:

- what was verified, with which tool and why, and within which bounds
- what the check found. Tell a counterexample as a short numbered sequence of steps in the code's words, with the harm and whether you reproduced it in the real code. When a picture helps, follow `../show-me/SKILL.md`
- how you saw the check fail
- how to run it, and what it does not cover
- if `/maintain-formal-verification-skill` is installed, that it brings the check back in line after changes that skipped it

Suggest a second target only if you found a close one.

## Examples

- `/create-formal-verification-skill the job queue` → `formal-job-queue` models claim and lease expiry in TLA+; both ways a job can run twice are replayed on the real code and reported, not fixed.
- "Can our invoice splitter lose a cent?" → property tests with generated totals; the hand-over calls this testing, not proof.
- A repo with one formatting helper → nothing qualifies: say so, suggest ordinary tests and write no skill.
- Not this skill: "launch the app and check the login page" (`/create-verification-skill`).
