---
name: commit-push-pr
description: Commit the current changes, push the branch, and open a GitHub pull request. Use when the user says "commit and push", "open a PR", "ship it", or runs /commit-push-pr.
disable-model-invocation: true
---

# Commit, push, open PR

Follow the built-in commit and PR rules (attribution lines, HEREDOC messages). This skill only adds the rules below.

## Stop conditions
- `git status` is clean and nothing is unpushed (`git log @{u}..` is empty, or with no upstream, no commits ahead of the base): say so and stop. A clean tree with unpushed commits still gets pushed and a PR.
- `gh pr view` finds a PR for this branch: push only and report that PR's URL. Do not create a second one.
- A pre-commit hook fails: fix the cause and make a new commit. Never use `--no-verify` and never amend a commit you have already pushed.

## Rules
- On `main`/`master`, branch first. Use prefixes `feat/`, `fix/`, `docs/`, `refactor/`.
- Stage the files you changed by name. Never use `git add -A`/`.`, and never stage `.env`, credentials or keys.
- The commit message is conventional and imperative (`fix: handle null response`). The PR title matches the commit subject.
- Push with `git push -u origin <branch>`, then `gh pr create --draft --title ... --body "$(cat <<'EOF' ... EOF)"` with the harness PR attribution line at the end of the body.
- Add labels when the PR has none: pick from `gh label list` (area/type) and post them with `gh api -X POST 'repos/{owner}/{repo}/issues/<n>/labels' -f 'labels[]=<name>'`. Leave `claude-review` and `human-review` alone.
- Report the PR URL.
