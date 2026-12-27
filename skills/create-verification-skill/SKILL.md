---
name: create-verification-skill
description: "Generates a project-local verification skill that launches a repo's app, drives it like a user (web, CLI/TUI, API, desktop) and captures proof, plus a seeded feature map. Not for writing unit or integration tests."
disable-model-invocation: true
---

# Create a verification skill

Generate `.agents/skills/verify-<app>/`: a skill that lets an agent launch this repo's real app, use a feature the way a user would, and keep evidence of what happened. Its reader is an agent that arrives mid-task and has never seen the app, so every command must work as written.

A verification skill is only worth having if it fails when the app is broken. Do not hand one over until you have seen every step run and a check go red.

## Rules for the whole run

- **Do not edit the app's source or config**, and never bypass a startup check. If startup needs a real code fix, stop and report it precisely: a skill written against a patched app teaches wrong steps.
- **Launch nothing until you know what it talks to** (step 1, Reach). Never production. Shared staging gets bounded, read-only queries only.
- **Never print or store secret values.** Read env files for key names only (`grep -oE '^(export )?[A-Z_][A-Z0-9_]*=' .env`, which skips lowercase names); for a URL, show only the host. No real credential goes into the skill, a log you keep, or the evidence.
- **Stop only what you started**, by recorded PID or container name, never by process name or port.
- **Do not commit or push unless asked.** Leave the files in the working tree and offer a commit on a branch.

## 1. Interview the repo, not the user

Answer these from the code and docs. Ask the user only what you cannot observe.

- **Existing:** is there already a `verify-*` skill in `.agents/skills/` or `.claude/skills/`? Then extend it: keep its name, harness, features and conventions such as the evidence folder, add what is missing (a second harness only for a surface the first cannot reach), and change the rest only where it fails in step 4. Never overwrite it or add a second one for the same app. A real folder under `.claude/skills/` stays where it is: write into it and skip the link in step 2.
- **Surface:** what does a user touch: web UI, CLI/TUI, desktop, mobile, API, library? With several, start with the one users depend on most. Map a second one when a feature exists only there; list the rest as not mapped.
- **Run:** the documented dev command, plus ports, migrations, seed data, auth and build steps.
- **Reach:** every database, API, queue, webhook, mail or payment service the app contacts, and where each address comes from: env files, config, defaults in code, variables exported in your shell. Give each one a local instance, a local stub that records what it received, or an explicit off switch. Unsetting a variable is not enough when the app loads `.env` itself, because the loader fills it back in; set it to a safe value, then confirm that the running app uses it, for example by the request the stub recorded.
- **Drive:** use the repo's own harness first (Playwright or Cypress setup, expect scripts, PTY helpers). Otherwise: a browser for web and Electron, plain processes for a CLI that prints and exits, tmux or a PTY for a TUI, HTTP for an API. Prefer tools already on the machine, or a pinned one-off dependency (`uvx`, `npx`, inline `uv run --script` metadata) that leaves the repo's manifest and lockfile alone; name any first-time download under Launch. Ask before a system-wide install.
- **Isolate:** can two runs work side by side (port, data dir, browser profile)? If not, launch must refuse when the port or data is in use.

If a missing asset that the app never uses blocks startup, such as a static dir the API does not serve, launch may create it, marked as verification scaffolding, and cleanup removes it.

## 2. Write the skill

`<app>` is the repo or app name in kebab-case. Create `.agents/skills/verify-<app>/`, or use the folder where the repo already keeps its skills. Then link it for Claude Code from the repo root, with `s` set to the folder you wrote:

```bash
s=.agents/skills/verify-<app>
p=.claude/skills/verify-<app>
[ -e "$p" ] && [ ! -L "$p" ] || { mkdir -p .claude/skills && ln -sfn "../../$s" "$p"; }
[ "$p" -ef "$s" ] || echo "$p does not lead to the new skill"
```

The command replaces an old link but leaves a real folder alone. If it prints a line, either that real folder holds an older version of this skill, so update the skill there instead, or `.claude/skills` leads to another folder: remove the link the command just made there and tell the user that Claude Code won't load the skill.

If git ignores either path (`git check-ignore -v <path>`), tell the user that it will not reach their team. If `.claude` or `.claude/skills` is a link, git can't look behind it: check that link instead.

`SKILL.md` needs frontmatter, or it never registers: `name: verify-<app>`, and a `description` with the app, the surface and when to use it. Then these sections, with real commands from this repo. The only placeholders left are values that launch prints and the arguments of a helper you document:

- **Launch:** from an empty data dir to a usable app, migrations and seed included. It must return (or say it runs in the background), print what later steps need, such as the run ID and URL, and wait until the app is *usable*: a health check can pass while the database is still loading. List the prerequisites, and which services are stubbed or off and so cannot be proved here. A CLI has no server: launch prepares the build and an isolated data path.
- **Doctor:** a read-only check that exits non-zero with the reason when the instance is not worth driving. It checks that our process is alive and owns the port, that it runs the current code (a version string that never changes proves nothing; compare a hash of the source files taken at launch or build, since a commit ID misses uncommitted edits), that the data and every external address are the isolated ones, and that auth works if there is any. For a CLI there is no process or port: check the run's data path, the source hash and that the binary starts.
- **Drive:** how to use the harness. Prefer stable handles (roles and accessible names, test IDs, prompt strings, routes) to coordinates and tab order. Say what persists between commands, such as page state or a login. Say what to do when a step fails: keep the evidence, run the remaining steps that do not depend on it, and repeat the journey once from a fresh launch to rule out a leftover state. The verdict is `works`, `works, known defects` (only steps marked `Known defect:` fail, with the recorded output) or `broken`.
- **Evidence:** a folder per run outside the scratch state, by default `~/.cache/verify-<app>/<run>/evidence/`, so it survives cleanup and stays out of git. Include the proof standards below.
- **Cleanup:** stops what this run started, removes its scratch state, keeps the evidence, and works after a failed or half-finished launch. Say when to run it: after the last step, and after a failed run too. Check that a PID is still our process before killing it. Validate the run ID, then delete that run's state files by name and `rmdir` the folder; a recursive delete on a computed path can hit the wrong tree, and safety hooks may block it.

Put launch, doctor and cleanup in one executable script when they take more than a line or two each, and show every invocation in the skill. When the app needs more than one process or service, add drive and bounded reads of the state worth checking (a DB query, a log tail) to that script, or every agent rebuilds them a little differently. The script reports state and exit codes; the agent decides what they prove. The script finds the repo root from its own location, so it also works in a copy of the repo. The next agent's shell may not keep variables or background jobs between calls, so each command must work in a fresh shell, given the run ID.

**Proof standards** to write into the generated skill, leaving out those that do not fit the surface:

- Go through the real user path, not internal setters, test-only endpoints or direct database writes. A `curl` POST does not prove that a form works.
- Capture the action, the state after it, and the side effect (row, file, message sent), read back through a second view.
- Wait for the result of *this* action. A check that already matched before the action, or before a debounce fired, proves nothing.
- Open each screenshot and look at it before calling a check passed.
- Watch what a dry-run or test mode really does (files, network, git refs) before trusting its name.
- A step that fails is the result. Report it; do not go around it.

## 3. Seed the feature map

Add `features/README.md` and one file for each feature users depend on most, up to five, found from routes, commands, menus and docs. List the other features you saw under `Not mapped yet` in the README.

Follow the shape of [`references/feature-map-example/`](references/feature-map-example/README.md). That app and its `control-notes` harness are invented: copy the structure, never the features or commands. Each feature file has an H1 with one paragraph, then exactly four H2s:

1. `Sub-features`: a short ID and one line per behavior, including the empty and error cases.
2. `How to get to it (user POV)`: every entry point. Proving one does not prove the others.
3. `Driving it with <harness>`: `Preconditions:`, then steps that pair a user action with an exact command and the observable result. A journey may create the data it needs, through user paths.
4. `Gotchas`: traps that waste or invalidate a run.

The expected result is what the app *should* do: take it from docs, labels and messages, and from what the code clearly sets out to do, such as a query that searches both title and body. Only when the intent is really unclear, leave it out and list it as a question in the hand-over. When the app misses its intent, keep the step and its expectation, note `Known defect:` with the exact wrong output in `Gotchas`, and report it. Never weaken a journey to make it pass.

## 4. Prove it

Use only the commands written in the generated files, each in a fresh shell. Fix the skill and rerun whatever the fix touched, and run cleanup after failed attempts too.

1. **Run it:** launch, doctor, drive every feature file, capture evidence, clean up. A step you could not run stays in the map only if it is marked `Not driven yet:` with the reason.
2. **See it fail:** for each feature, show that its check can go red. Break that behavior in a throwaway copy, launch the copy with the skill, and run the journey. The command below leaves out git-ignored files; add one `':(exclude)<env file>'` for each tracked file that holds secrets, and let Launch's exported values replace them. Without git, copy the tree by hand and leave out env files, dependencies and state. Install or link its dependencies as the skill's Launch says, and delete the copy after its check. One break per feature is the minimum; name the error cases and side effects that you never saw fail, and any copy you leave behind. If a copy cannot run, skip the user action instead and run the check: it must fail. A break that stops the app from launching shows nothing; pick another. A check that stays green is broken; fix it. Also run doctor once against a cleaned-up run: it must fail.

   ```bash
   copy=$(mktemp -d -p <scratch dir>) && git ls-files -coz --exclude-standard -- . ':(exclude)<env file>' | tar --null --no-recursion -T - -cf - | tar -xf - -C "$copy"
   ```

3. **Hand it to a stranger:** if you can start a subagent, give a fresh one only the skill's path and "verify that <feature> works". Wherever it guesses, retries or asks, the skill is unclear; fix that and rerun the steps you changed. One such test is enough. Without subagents, report this as not done.
4. **Check what is left:** the evidence is still at the named path, no process, port or container from the run remains, `git status` shows only the skill and its link, and neither the skill nor the evidence holds a secret.

If you proved it on a stand-in, such as a container for a fresh VM, list each setup step the stand-in did that the real target will not. Those stay unverified.

## 5. Hand over

Report, briefly:

- **Proved:** a row per feature: `feature | driven | seen failing by | evidence path`.
- **Not proved:** steps not driven, services stubbed or off, platforms not tried.
- **App defects** found, with steps to reproduce. They are not fixed here.
- **Questions** about behavior that nothing documents.
- **Warnings** about the repo, such as a default dev command that reaches production.
- **Upkeep:** a change to a route, command or label updates its feature file in the same change; `/maintain-verification-skill` audits the map later.

If you could not get the app running, say what blocked it and what would unblock it. Do not hand over an unrun skill as finished.

## Examples

- `/create-verification-skill` in a web app → `verify-<app>` drives the UI in a browser; every mapped feature was run and seen failing.
- "Give agents a scripted way to prove the CLI works" → each drive is a plain process with an isolated data file; stdout, stderr and exit code are kept.
- "Search has no verification yet", with a `verify-*` skill present → a search feature is added to that skill.
- `.env` points at a production API → the address is replaced with a local recording stub, and the user is warned.
- Not this skill: "add a unit test for `parse_args`".

Generated frontmatter for a FastAPI + React repo named `sample-dashboard`:

```yaml
---
name: verify-sample-dashboard
description: Launch sample-dashboard locally, drive its React UI with Playwright and its API with curl, and capture screenshots and responses as proof. Use to verify any dashboard or API change end to end.
---
```
