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

- **Safe to run.** Before you run any repo code, list the databases and services it connects to, defaults and env files included, and point each at a local instance or a stub. Read env files for key names only (`grep -oE '^[[:space:]]*(export[[:space:]]+)?[A-Za-z_][A-Za-z0-9_.-]*[[:space:]]*=[[:space:]]*[^=[:space:]]' .env | sed 's/[[:space:]]*=.*/=/'`, which skips keys without a value); for a URL, show only the host.
- **True to the code.** Every part of the model or proof points to a `path:line` a reviewer can open. One indivisible step in the verification is one indivisible step in the code: a read followed by a write is two steps unless a lock or a transaction makes it one. Check what the database or library really guarantees instead of assuming. Names come from this repo.
- **Able to fail.** Show the property failing on a broken variant, such as a removed check or a reordered step. Also confirm that the model does something: the interesting states are reached, not ruled out by a constraint.
- **Real counterexamples.** Replay each counterexample against the real code, step by step, as a test or script. If a step can't happen in the code, the model is wrong: fix it and say what was wrong.
- **Every cause.** A checker may stop at the first counterexample. After each one, remove its cause in a scratch copy (of the model, or of the code for a tool that runs on the code) and rerun until it passes. One pass of a tool that picks random inputs, such as property tests, proves little. For each known cause, take a copy where only that cause is left, and raise the number of examples or narrow the generators until 20 of 20 runs find it, with new seeds and no saved failures. Then run the copy with no known cause left 20 times too. The check you hand over uses the settings that find every known cause, plus a run over the full range of inputs if you narrowed the generators. If that takes too long, put the hit rate you reached under **Limits**. Report every cause found.
- **Honest about scope.** State the bounds, the assumptions and what is left out. A pass covers the model or the bound, not the whole system.
- **Cheap to rerun.** One command, a pinned tool version, and a run short enough to use on every relevant change. Send the tool's working files to a temp dir, never the repo (for TLC, `-metadir <dir>`; 1.8.0 and later also need `-noGenerateSpecTE`).

## 4. Write the skill

Write it to `.agents/skills/formal-<area>/`, or to the folder where the repo already keeps its skills, with the model, proof or tests, any config and the run script inside. Don't name it `verify-*`: other skills expect that name to launch the app. Link it for Claude Code from the repo root, with `s` set to the folder you wrote. If a skill with that name already checks another property, leave it alone and pick a more specific name:

```bash
s=.agents/skills/<name>
p=.claude/skills/<name>
[ -e "$p" ] && [ ! -L "$p" ] || { mkdir -p .claude/skills && ln -sfn "../../$s" "$p"; }
[ "$p" -ef "$s" ] || echo "$p does not lead to the new skill"
```

The command replaces an old link but leaves a real folder alone. If it prints a line, either that real folder holds an older version of this skill, so update the skill there instead and delete the folder you just wrote, or `.claude/skills` leads to another folder: remove the link the command just made there and tell the user that Claude Code won't load the skill.

If git ignores either path (`git check-ignore -v <path>`), tell the user that it will not reach their team. If `.claude` or `.claude/skills` is a link, git can't look behind it: check that link instead.

The skill needs frontmatter with `name` and a `description` that names the area and says when to use it, or it never registers. Use the repo's real commands, paths and nouns, and leave no placeholders. Sections:

- **Property:** the property and the harm of breaking it, one plain sentence each.
- **Covers:** the files and functions each check describes, and the **sync commit**: the commit where you last confirmed that. Prefer a commit already on the main branch when the covered code and what the assumptions rest on are the same there, because a squash merge drops branch commits. If the covered code is uncommitted, say so instead of naming a commit. Also list what each assumption rests on, such as the migrations folder, the database config, or the pinned version of a library whose guarantee you rely on. If the property protects shared state (a table, fields, a lock, a file), name it and give a search for every place that writes it, new files included, with the expected hits by file and function. Search for every name the code uses for that state, such as the table, its model class and the functions that write it, not for the statements that write it today, and leave out this skill's own folder: `git grep --untracked -niE '<names>' -- . ':(exclude)<skill folder>'`. Mark which hits write. A change that touches the covered code or an assumption, or adds a writer, needs the check.
- **Run:** first `git diff <sync commit> -- <covered and assumption paths>`, which also shows uncommitted edits, `git status --short -- <the same paths>` for new files, and the search for writers. If the covered code or an assumption changed, on purpose or not, or the search finds a new writer, follow **Changing it** before a pass counts: a model never reads the code. If there is no sync commit, or `git cat-file -e <sync commit>` fails, compare all the covered code and the assumptions with the model, proof or tests instead, and record a new sync commit once they match. Then the one command, the prerequisites, the local instance or stub for each database and service the code reaches (the run and replay scripts set these themselves and check that the code really uses them: an app that loads `.env` itself can override a variable; they also stop what they started, even after a failure, by recorded PID or container name), how long it takes, what a pass and a fail look like, and the rule never to run the real code against production or shared services.
- **Reading a failure:** how to tell a real bug from a modeling error, by replaying the counterexample against the code. List the known counterexamples that are not fixed yet, and how to check for new ones behind them, such as a switch in the model that turns each known cause off.
- **Changing it:** how to update the model, proof or property tests to match changed code, and **Covers** with them: the covered files and functions, the assumptions, and the expected hits of the search. Never weaken the property or leave out inputs to get a pass: report the finding and add it to the known counterexamples. Then show that the updated check can still fail: in a scratch copy where it passes, break the property and see it go red (with random inputs, in 20 of 20 runs). Move the sync commit only after that, and after confirming that they describe the new code.
- **Limits:** bounds, assumptions and what is not covered.

## 5. Prove it before handing over

Follow the generated skill once, as the next agent would. Work in a scratch clone of the repo (`git clone`, not a copied folder: a copied worktree still writes to the original's git index), with the uncommitted files copied in, the new skill included, but no env file with real values. If the check already fails there, first fix each finding in the copy, in the code and the model, until it passes. Any change that restores the property will do; it is not a proposed fix. Then break the property in the copy's code, update the model, proof or tests as **Changing it** says, and run the check: it must go red, and the counterexample must go through the step you broke. With random inputs, choose a break that the check catches in 20 of 20 runs.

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
