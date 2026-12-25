---
name: maintain-verification-skill
description: "Audits a repo's verify-* skill and feature map against the current app: reads every feature's source, drives each feature live, checks that its checks can still fail, and drafts one change of proven corrections. Not for generating a new verify skill or fixing product bugs."
disable-model-invocation: true
---

# Maintain a verification skill

Bring a skill made by `/create-verification-skill` (or any project-local verification skill with a feature map) back in line with the app. It goes wrong in three ways, and the third is the easiest to miss:

- **It fails on a working app:** a route, label, port or version moved.
- **It leaves something out:** a new feature, a new entry point, a new outside service.
- **It passes on a broken app:** a step whose result looks the same whether or not the feature works.

Cover every feature: read its source and drive it live. Do not re-prove every sentence.

## Rules for the whole run

- **Edit only the verification skill's own directory.** Never edit the app, its config or its docs.
- **Never change an expected result just because the app no longer meets it.** That is a product bug until something shows the change was meant (step 4).
- **Launch nothing until you know what the app talks to today** (step 2). Never production; bounded, read-only queries only on shared staging; dedicated test accounts; paid calls and outbound messages stubbed. Follow the live-test rules in the repo's own docs, and in `~/.claude/REVIEW.md` if that file exists.
- **Never print or store secret values.** Read env files for key names only (`grep -oE '^(export )?[A-Z_][A-Z0-9_]*=' .env`, which skips lowercase names); for a URL, show only the host. Env files are often tracked, so find them first (`git ls-files | grep -i env`) and leave them out of every `cat`, `git diff`, `git show` and search that prints lines: `git diff <range> -- . ':!settings.env'`. In a throwaway copy, override a value with an exported variable instead of editing the file.
- **Stop only what you started**, by recorded PID or container name. If a cleanup command is refused, list what is left instead of working around the refusal.
- **Do not push or open a PR without a yes.**
- **Nobody may be there to answer.** Every step that says ask becomes a numbered question in the report. Never guess the answer. Stop only when the rest depends on it (which skill, which base branch, whether to push); otherwise leave that item as it is and finish the others.

## 1. Find the skill and set up

1. Find the project-local skill with launch and drive sections and a feature map, usually `.agents/skills/verify-*/`. `.claude/skills/verify-*` may link to it; both paths are one skill. Several: ask which one. None: stop and point at `/create-verification-skill`.
2. If the user's checkout holds the skill, or changes to it, that the default branch lacks (uncommitted or on an unmerged branch), say so and ask whether to base the run on that branch, once uncommitted files are committed, or stop.
3. Work in a fresh worktree, `git worktree add --detach <path> <base>`, where the base is the up-to-date default branch, the local one if there is no remote, or the branch picked above. Create a branch only when there is something to commit (step 6). A worktree has no git-ignored files: install or link what the skill's Launch needs, and stop if it needs a secret you cannot supply without printing it.
4. Keep run notes, evidence and broken copies under `~/.cache/maintain-verification-skill/<run>/` (`notes/`, `evidence/`, `copy/`), never in the repo, and never commit them. Use a short run ID so every command can name the same folder.

## 2. Read before launching

- **Reach:** list every database, API, queue, webhook, mail or payment service that the app contacts now, and where each address comes from: env files, config, defaults in code, exported variables. A starting point: `rg -l -i --hidden "[a-z][a-z0-9+.-]*://|_URL|_HOST|WEBHOOK|SMTP|DSN" -g '!node_modules' -g '!.git'` lists the files without printing values; then read the key names in every env file the app loads itself. Compare that with what Launch isolates. An address it does not isolate is drift, and the most urgent kind, since the skill's own launch command would then hit the real service: fix Launch with a local instance, a recording stub or an explicit off switch before you run it. Unsetting a variable is not enough when the app loads an env file itself. Doctor must check it too.
- **Index:** compare the map's README with its sibling files. Note missing, extra, duplicate and dead entries.
- **History:** `git log` since the skill's directory last changed shows where drift is likely. It is a hint, not a filter: every feature still gets read.
- **Features:** one read-only subagent per feature file (for example `Explore`), run side by side; without subagents, read them yourself. Each reads the source behind the feature and returns: how it works for a user, its entry points, likely drift with `path:line`, steps that would pass on a broken app, and one live recipe. They do not launch the app or edit files. Put the secrets rule above in each one's prompt, with the env files it must not print. Check the drift they cite before acting on it.
- **Missing surfaces:** compare the routes, commands and menus in the source with the map. For each one that is neither mapped nor under `Not mapped yet`, add a feature file if users depend on it, or list it there. A new entry point to a mapped feature goes in that feature's file. A route that only operations or the harness use, such as a health check, is not a missing surface.

**Would this step notice?** For each step, ask what it would print if the feature did nothing. If the answer is "the same", it is a weak check. Usual causes: it trusts the app's own reply (`{"deleted": 1}`, a success toast, exit code 0) without reading the state back; it matches text that was there before the action; or it never compares the result with anything.

Judge a weak step against the whole map: if another step would fail when that feature breaks, the check is not weak. Do not hunt for rarer breaks, such as a delete that removes every note, or polish steps that work. An audit of a healthy skill ends `clean`.

## 3. Drive every feature

Required even when the source looks clean. You do all the driving, with the skill's own commands and launch model: one long-lived instance for servers and UIs, a fresh session per drive for short CLIs. Merge recipes that can share an app state, and reset or relaunch when a feature needs a state that an earlier drive spoiled, such as an empty database.

- Run doctor before the first drive, on each fresh session, and after any failed drive. If doctor passes but the app is stuck, reset or relaunch.
- Run each step as written before you correct it, unless step 2 showed it is unsafe. The failing output is the proof of drift.
- For a weak check, also do the read-back it lacks. The feature behind it may have been broken for a while.
- Retry each `Known defect:` and `Not driven yet:` step. Remove the note if the step now passes, and update it if the output changed.
- If launch or doctor fails because the skill is out of date, fix that, restart only what the fix touches, and carry on. Try twice before you call the run `blocked`.
- A feature you cannot drive is `verified-unreachable` only with the exact prerequisite (auth, entitlement, OS, outside state, or a rule above) and the route you tried. If the map does not name that prerequisite, add it.

## 4. Sort what you found

| What you saw | What it is | What to do |
|---|---|---|
| The step fails, the feature works another way, and docs, changelog, commit message or UI show that the change was meant | Doc drift | Correct the map |
| The feature works but the harness cannot reach or check it | Harness gap | Fix the skill's script; keep it executable, with its invocation shown in the skill |
| The step passes when the feature does nothing, and no other step in the map would fail | Weak check | Strengthen it, usually with a read-back through a second view |
| The app misses what its docs, labels, the map or the code's clear purpose promise, new or old | Product bug | Report it. Keep or add the step with the right expectation, so that it fails until the app is fixed |
| Behavior changed and nothing shows whether that was meant | Question | Leave the map as it is and ask |

Do not add a `Known defect:` note for a bug you just found: it would turn the skill's verdict from `broken` into an accepted failure. Offer it in the report; that is the user's call.

## 5. Prove the corrections

- **Green:** run every step, script and launch change you made once more, exactly as now written, in a fresh shell. A step that fails only because of a reported product bug counts as proven when its output shows that bug.
- **Red:** show that every check you added or strengthened can fail. Break the behavior in a throwaway copy, launch the copy with the skill and run the step. A check already seen failing on a real product bug needs no other break. A break that stops the app from launching shows nothing; pick another. This copies the tree without git-ignored files; add one `':(exclude)<env file>'` for each tracked file that holds secrets, and let Launch's exported values replace them:

  ```bash
  mkdir -p ~/.cache/maintain-verification-skill/<run>/copy && copy=$(mktemp -d -p ~/.cache/maintain-verification-skill/<run>/copy) && git ls-files -coz --exclude-standard -- . ':(exclude)<env file>' | tar --null --no-recursion -T - -cf - | tar -xf - -C "$copy"
  ```

- A changed step that an unmet prerequisite keeps from being driven may ship if the source backs it. Mark it `Not driven yet:` with the reason in the map, and "not proven live" in the report.
- **Leftovers:** run cleanup after the last drive and delete the broken copies. No process, port or container from the run remains, the evidence is still at its path, nothing in `notes/`, `evidence/` or `copy/` holds a secret, and `git status` shows changes only in the skill's directory.

## 6. Ship or stop

Pick one outcome and say which:

- **clean:** every feature was read and driven, and nothing in the skill needs changing. No commit.
- **changed:** one branch holds proven corrections.
- **blocked:** coverage could not finish, no feature could be driven, or a correction could not be proven or shipped safely. Say what blocked it and what would unblock it.

Product bugs do not change the outcome, and `verified-unreachable` features count as covered. Name both next to it.

- **For changed:** re-read each changed file, create the run's branch (`git switch -c <name>`) and commit, show the diff with the proof of each correction, and ask before pushing. On a yes, open one draft PR. With no remote, stop at the commit.
- **For every outcome:** if evidence landed untracked inside the worktree, move it out and check that it arrived.
- **For clean or blocked:** remove the worktree if it has no changes. Report any worktree, branch or copy you leave behind.

## Report

- **Outcome** with the number of product bugs, such as `changed, 2 product bugs`, and the commit that was checked.
- **Warnings** first if the old launch command could reach a real service: anyone who used it since that change may have sent data there.
- **Coverage:** a row per feature: `feature | source | live | evidence path or unmet prerequisite`.
- **Corrections:** what was wrong, the output that showed it, and how the new check was seen failing.
- **Product bugs:** steps to reproduce, expected and actual result, and the commit that caused a regression. They are not fixed here; offer `/diagnose`.
- **Questions** about changes whose intent is unclear.

## Examples

- One `verify-*` skill, no drift → every feature read and driven: `clean`, nothing committed.
- A route was renamed in a commit that says so → the feature file is corrected and driven again: `changed`, diff shown before any push.
- Saving a note now fails → the map keeps its expectation and the failure is reported: `clean, 1 product bug`.
- The delete step only checked for a 200, and the note was still there afterwards → a read-back step is added, which fails on today's app: `changed, 1 product bug`.
- The app gained a webhook that Launch does not stub → Launch is fixed before the app is started, and the user is warned.
