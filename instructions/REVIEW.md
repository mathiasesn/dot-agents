# Review context

This applies whenever you review code or launch review subagents. That includes the built-in /simplify and /code-review, /full-review and the review step of /orchestrate.

## The context file

Path: `$(git rev-parse --path-format=absolute --git-common-dir)/review-context/<branch>.md`, where `<branch>` is the head branch under review (for a PR, its `headRefName`), with `/` replaced by `-`. For a commit or range target, or a detached HEAD, use the short head SHA instead of the branch. The file lives inside `.git`: it is never committed, every worktree can see it, and it survives across sessions.

If the file exists, read it and refresh every section except Intent and Baselines (where runs of `orch start` began: leave it as it is, above Intent). Add to Intent, but keep whatever /orchestrate wrote there. Replace Intent only when it describes earlier, unrelated work on the same branch. Leave the `## Protected tests` section byte for byte as it is, even when you replace Intent: only `orch tests` writes it, and text you quote into the file must not contain that heading as a line. If the file does not exist, create it with these sections:

- **Intent:** what the change is for. From /orchestrate: the user's request verbatim, the success criteria, the plan, decisions made, trade-offs accepted, and what is out of scope. Otherwise: the PR title and body plus any linked issue (`gh issue view <n>`), or the commit messages, or what the user said in the conversation. If none of these exist, write `none given`.
- **Range:** base → head SHAs, the exact diff command, and `git diff --stat` for the range.
- **Commits:** `git log --format='%h %s%n%b' <base>..<head>` (skip for uncommitted changes).
- **Dependency changes:** for each manifest or lockfile in the diff (`pyproject.toml`, `uv.lock`, `package.json`, …), the packages that changed as `name old → new`.
- **Deploy and config changes:** touched compose, k8s, CI, Dockerfile and `.env` example files, and any env vars or config keys the diff adds or removes.
- **Callers:** for each function, method, class or exported constant the diff changes, renames or removes, every place outside the diff that uses it, as `path:line`. Find them with the LSP's find-references when it is available, else `rg -n -w '<name>'` across the repo, skipping the definition itself. List at most 20 per name and add `(+N more)` when cut. Names that are new in the diff and only used inside it need no entry.
- **Wrapping control flow:** for each caller listed under Callers, any loop, retry, `except` or `__main__` that encloses the call, as `path:line · <kind>` (e.g. `worker.py:88 · while True + except Exception`). Write `none` for a name with no such wrapper.
- **Sibling files:** for each changed worker, handler, endpoint or job, the files that do the same job in parallel (same directory or naming pattern, same base class or decorator), as `path · changed|unchanged`. Skip when there are none.
- **Dependency source:** for each package under Dependency changes, the installed version and path in the repo dir (`python -c 'import pkg; print(pkg.__version__, pkg.__file__)'`, `.venv/lib/*/site-packages/<pkg>` or `node_modules/<pkg>/package.json`), or `not installed`. Fill this in before any subagent can install dependencies.

## What every review subagent gets

Add `Context file: <path>` to its prompt, plus these rules verbatim:

- Read the context file before you start. It says what the change is meant to do, which commits it contains, and which dependencies and deploy files it touches. Judge the code against that intent, and flag it when they disagree.
- The diff is where to start, not the limit of what you may read. Read every touched function in full, and open any file in the repo that helps: callers, sibling files that do the same job, tests, deploy files, and the installed source of changed dependencies. Find that source with `python -c 'import pkg; print(pkg.__file__)'`, `.venv/lib/*/site-packages/<pkg>` or `node_modules/<pkg>`, never with `find /` or `find ~`.
- A problem on an unchanged line counts when it is in a touched file and the change makes it reachable, more likely or more costly.

The built-in /simplify only says to pass each agent "the diff and one of the four angles". Add the context file and the first two rules to each of its agents as well. Its own rule to keep fixes inside the diff still applies, so leave out the third rule.

## Live test is mandatory

A review is not finished until the change has been exercised for real. Reading code and running unit tests do not count. Run the changed code path and observe its actual behaviour: start the app and click through it, call the endpoint, run the CLI or job on real input, or import the function and run it on realistic data. Pick whichever fits the change, but do at least one.

- If the repo has a verify skill (`.agents/skills/verify-*` or `.claude/skills/verify-*`), drive the app the way it says and cover every entry point its feature map lists for the changed features.
- Report what you ran, the exact command or steps, and what you observed. A review without this section is incomplete.
- When live testing is a step or a reviewer subagent (for example in /code-review, /full-review or /orchestrate), it is mandatory. Never skip it, mark it optional, or drop it because it failed or timed out.
- If the setup is missing (env file, credentials, a service, test data), try to set it up first (e.g. copy gitignored `.env` from the main checkout, use dedicated test accounts). If it points at shared staging services (check `ENVIRONMENT`), only read-only, bounded queries are allowed. Never print an env file's values: read key names only (`grep -oE '^(export )?[A-Z_][A-Z0-9_]*=' .env`), and pass values to commands through the environment.
- Start every container you need for a test (databases, k3s/kind, runners, probes) with `--rm --memory=4g --label review=1 --name <your-prefix>-<what>`, or in a compose file add `mem_limit: 4g` and `labels: [review=1]` and run it with `-p <your-prefix>`. When the test is done, remove them: `docker ps -aq --filter label=review=1 --filter name=<your-prefix> | xargs -r docker rm -f`. A timer force-removes any `review=1` container older than 24h, so never rely on one surviving that long.
- If you still cannot run it, stop. Tell me exactly what blocked you and what you need, and do not deliver the review as complete.
