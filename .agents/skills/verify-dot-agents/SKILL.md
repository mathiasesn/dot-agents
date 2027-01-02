---
name: verify-dot-agents
description: "Verify dot-agents, the sync CLI (./sync.sh) that installs skills, commands, agents, instructions and MCP config into five coding harnesses, by running it in a throwaway copy with a temporary HOME and reading back the files. Use to verify or review any change to sync.py, sync.sh, the distributed files or the install lifecycle."
---

# Verify dot-agents

One short command drives the real `./sync.sh` through preview, install, repeat, update, add, prune and a malformed-config failure. The [feature map](features/README.md) lists what each step proves and which focused tests to add for a change.

A temporary HOME is **not a sandbox**: the code under test runs as you and can reach anything you can. Run code you did not write only as in [Another author's PR](#another-authors-pr).

## Launch

Nothing stays running and nothing needs a login or a download. From the repo root of a clean checkout or a clean export:

```bash
env -u VIRTUAL_ENV -u CONDA_PREFIX uv run --offline --directory / --no-config --no-project --python '>=3.11' python -I "$PWD/.agents/skills/verify-dot-agents/verify.py"
```

Needs `uv`, Python 3.11 or newer (also as `python3` in the interpreter's directory or a system one), Bash, Git 2.31 or newer, POSIX symlinks and a writable temporary directory outside the repo that allows running scripts (not mounted `noexec`).

The helper copies the whole source. With Git, it refuses uncommitted or untracked changes, so commit first, or export the working tree and run the command from the export. In a checkout it copies only tracked files, so files that the repo's `.gitignore` or `.git/info/exclude` hides are left out. If one of those is a command, agent, workflow or skill that `./sync.sh` would install from this checkout, the run is exit 2 and names it. It refuses a tracked `.env`, `.env.local`, `test_accounts.json` or `release-test.config.json`, and any of these in an export: they are never copied, and a run without them would not cover the source. One that Git ignores is not part of the source: a checkout run and the export below leave it out without a message. An export has no commit, so the evidence says `unknown (export)` and identifies the source by content hash. A file that only your global gitignore hides counts as untracked too. Commit or remove such a file: the export leaves out ignored files as well, and stops if `./sync.sh` would install one. To export the working tree and run from the export:

```bash
copy=$(mktemp -d) &&
(
  set -o pipefail
  git ls-files -coz --exclude-standard |
    while IFS= read -r -d '' f; do if [ -e "$f" ] || [ -L "$f" ]; then printf '%s\0' "$f"; fi; done |
    tar --null --no-recursion -T - -cf - | tar -xf - -C "$copy" &&
    missing=$(for d in commands agents plugins workflows skills; do [ ! -d "$d" ] || /usr/bin/find -L "$d" -maxdepth 2 || exit 1; done |
      grep -E '^((commands|agents)/[^/]+\.md|(plugins|workflows)/[^/]+\.js|skills/[^/]+/SKILL\.md)$' |
      while IFS= read -r f; do [ ! -e "$f" ] || [ -e "$copy/$f" ] || printf '%s\n' "$f"; done) &&
    if [ -n "$missing" ]; then printf 'ignored by git, but ./sync.sh installs them:\n%s\n' "$missing" >&2; false; fi
) || (exit 2) &&
cd "$copy" &&
env -u VIRTUAL_ENV -u CONDA_PREFIX uv run --offline --directory / --no-config --no-project --python '>=3.11' python -I "$PWD/.agents/skills/verify-dot-agents/verify.py"
```

The loop leaves out files that you deleted but did not stage. If `tar` can't read a file, the block stops with its error before the helper starts. Every stop there is exit 2: nothing was tested. Keep the full path of `find`: a hook such as RTK's rewrites a plain `find` into one that ignores `-L`, and then the block misses ignored files. A `could not open directory` or `Permission denied` line from `git` means that the export is incomplete, even if the helper then runs.

If the source lacks `sync.sh`, `mcp.json` or one of the directories that `sync.py` installs from, the run is exit 2 and the `BLOCKED:` line names what is missing, so check whether the change removed it.

## Doctor

Part of the same command, before anything is driven. First the prerequisites: the paths are isolated, the scratch repo has its own Git directory, `python3` is new enough, a Bash script can run from the scratch directory and the copy matches the source hash. A failure there is exit 2. Then `./sync.sh --help` must start, exit 0 in time and change nothing: a failure there is in the code under test, so it is exit 1.

## Drive

The helper takes no options. It copies the source files into a private run directory, replaces `mcp.json` with a fake server (after checking that the real one parses and that its servers have the types the sync relies on), gives every child an environment built from nothing and drives the [install journey](features/install.md).

| Exit | Meaning |
| --- | --- |
| 0 | `works`: every observation matched, including exit 1 for the malformed config. |
| 1 | `broken`: a mismatch, an unexpected exit or a timeout, also from `./sync.sh --help`, scratch files it could not remove, or a report that could not be written safely. A `BROKEN:` line says why a run stopped early. |
| 2 | `blocked, not tested`: unsafe or unmet setup, or interrupted. The `BLOCKED:` line says why. |

The install check accounts for every new or changed file, so a change that installs a new kind of file, a new destination or a hook on purpose is also `broken` until `check_install` in `verify.py` expects it. The same goes for renaming or removing the `full-review` skill, one of the four instruction files or a managed hook, which `check_install` expects by name. Update it in the same change. When you review such a change with an older helper, say which `FAIL` lines are the intended ones instead of reporting a plain `broken`.

On failure, keep the first evidence directory and run the command once more to rule out a fluke. Report both runs: a passing retry never erases a failure. After exit 2, fix the setup, never the check.

## Evidence

The first line of stdout is `evidence: <dir>`, for every run that got as far as creating its run directory. `<dir>/report.json` holds the verdict per feature ID, the source identity, and for each step the command, exit code, counts of output lines per kind and expected against actual observations. It holds logical paths only (`$HOME`, `$REPO`, ...) and never raw output, config or environment. The run directory is under `TMPDIR`: copy the report elsewhere if it must survive cleanup of `/tmp`. Do not commit it.

A `FAIL` line and each step in the report name the scratch state they ran in: `fresh` (no config files), `positive` (seeded user files), `negative` (seeded) or `bare` (empty). In the last two one config file is malformed at a time, and the line also names it. The `FAIL` line ends with the expected and actual values, each cut after 500 characters; the report has them in full. If the evidence is held because it contains private text, the line leaves them out.

A `WARNING` line names the steps where `./sync.sh` printed a warning, such as the Antigravity rule being over its size cap. It does not change the verdict, but report it. To read the warning of your own code, run this from an export of it. It prints only warnings and errors and writes nothing outside its new home:

```bash
env -i PATH="$PATH" HOME="$(mktemp -d)" GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null PYTHONDONTWRITEBYTECODE=1 ./sync.sh --dry-run > /dev/null
```

Keep the empty environment: an inherited `CLAUDE_CONFIG_DIR`, `CODEX_HOME` or `PI_CODING_AGENT_DIR` points at your real config. If the dry run prints no warning, only a real sync does: report it as unread. For another author's PR, never run this on the host: report only that a warning appeared.

In your report give the command, the exit code, the evidence path, the failed checks, and say that no harness client was run.

## Cleanup

The helper removes its own scratch state, also after a failure, Ctrl-C or SIGTERM, and keeps the evidence. A `LEFTOVER <path>` line names anything it could not remove: report it. An otherwise green run then exits 1. The export block leaves its copy of your working tree in `$copy`, and the `env -i` commands leave their temporary HOME: remove them when you are done. Nothing keeps running.

## Another author's PR

Take the skill and helper from the tip of the default branch and run the PR's code only in the networkless runner. If you cannot (no Docker, no image, no copy of this skill on the default branch), report **NOT TESTED** and why. Never fall back to the host.

Work from a checkout of the default branch, never with the PR checked out: this skill, the runner file and the Git hooks would then be the PR's.

The image is `full-review-runner:py3.12`. Build it from the trusted runner file if `docker image inspect full-review-runner:py3.12` fails:

```bash
docker build -t full-review-runner:py3.12 -f ~/.claude/skills/full-review/references/runner.Dockerfile ~/.claude/skills/full-review/references
```

Get the PR's head, the tip of its base branch and the tip of the default branch. The last two are the same commit unless the PR is stacked on another one, whose branch nobody has reviewed yet:

```bash
git -c core.hooksPath=/dev/null fetch origin refs/pull/<number>/head && echo "candidate=$(git rev-parse FETCH_HEAD)"
git -c core.hooksPath=/dev/null fetch origin "refs/heads/$(gh pr view <number> --json baseRefName -q .baseRefName)" && echo "base=$(git rev-parse FETCH_HEAD)"
git -c core.hooksPath=/dev/null fetch origin "refs/heads/$(gh repo view --json defaultBranchRef -q .defaultBranchRef.name)" && echo "trusted=$(git rev-parse FETCH_HEAD)"
```

Then run this from the repo root. It tests the PR as merged into that base, so the helper matches the code and an older PR is not blamed for what its base gained. A PR that conflicts with its base is NOT TESTED: ask for a rebase. For a stacked PR the helper can be older than the branch below it: see [Drive](#drive) for intended `FAIL` lines. The export leaves out `.agents` and `.claude`, so it cannot plant a linked parent where the trusted helper goes (a PR with a source link into them is exit 2), and Git reads attributes from an empty tree (Git 2.41 or newer), so the PR's `.gitattributes` can't drop or rewrite files or run a filter of yours on the host. The container starts in `/`, not in the export, so `uv` can't pick up a `.venv` or `.python-version` from the PR. Git hooks are off, because `./sync.sh` points them at files in the checkout:

```bash
candidate=<candidate SHA> base=<base SHA> trusted=<trusted SHA>
work=$(mktemp -d) code=2
export=$work/export out=$work/out index=$work/index none=$(git hash-object -t tree /dev/null)
if git cat-file -e "$trusted:.agents/skills/verify-dot-agents/verify.py" && mkdir "$export" "$out" &&
  tree=$(git -c core.hooksPath=/dev/null --attr-source="$none" merge-tree --write-tree "$base" "$candidate") &&
  GIT_INDEX_FILE=$index git -c core.hooksPath=/dev/null read-tree "$tree" &&
  GIT_INDEX_FILE=$index git -c core.hooksPath=/dev/null ls-files -z -- . ':(exclude,icase).agents' ':(exclude,icase).claude' |
    GIT_INDEX_FILE=$index git -c core.hooksPath=/dev/null --attr-source="$none" checkout-index -z --stdin --prefix="$export/" &&
  git archive "$trusted" -- .agents/skills/verify-dot-agents .claude/skills/verify-dot-agents | tar -xf - -C "$export"
then
  if docker run --rm --memory=4g --label review=1 --name "fr-verify-$$" --network none --user "$(id -u):$(id -g)" \
    -e HOME=/tmp -e TMPDIR=/out -v "$export:/w:ro" -v "$out:/out" -w / full-review-runner:py3.12 \
    timeout -k 30 900 uv run --offline --directory / --no-config --no-project python -I /w/.agents/skills/verify-dot-agents/verify.py
  then code=0; else code=$?; fi
  if [ "$code" -gt 2 ]; then echo "exit=$code NOT TESTED, the container failed: read nothing under $out"
  elif [ -z "$(find "$out" ! -type f ! -type d 2>&1)" ]; then echo "exit=$code evidence under $out"
  else code=1; echo "exit=$code TAMPERED: read nothing under $out"; fi
else echo "exit=$code NOT TESTED: a merge conflict, no export, or no copy of this skill on the default branch"; fi
(exit "$code")
```

Take the verdict only from the recipe's exit status, which the last line also prints as `exit=`: 0, 1 and 2 as in the table above, 1 for tampered, 2 for NOT TESTED. Any other code means that the container failed, ran out of time (124) or was killed, which the PR's code can also cause: report NOT TESTED with that code.

The PR's code can write anything under `$out`, so `report.json` and the lines above the last one can be forged: use them to find a failure, never as proof of `works`. Read nothing there before the tamper check has passed: a link or other special entry could lead a read on the host to one of your files. `TAMPERED` also covers a directory that can't be read, which a merely broken PR can leave behind (then `LEFTOVER` lines name it). `works` says that the install behaved in this run, not that the code is harmless: read the diff too.

To run the focused tests of the feature map, replace the last line of the `docker run` command with `timeout -k 30 900 uv run --offline --directory / --no-config --no-project python /w/scripts/test_sync.py <tests>`. `<tests>` is only the test names from the map, without its `env -i ...` prefix.

The printed `/out/...` evidence path is the same path under `$out` on the host. The recipe leaves its `mktemp` directory in place, which also holds a copy of the PR's code: remove it when you are done.
