---
name: gh-cli
description: Interact with GitHub using the gh CLI — PRs, issues, reviews, comments, CI runs, and repo operations. Use when the user wants to view, create, comment on, review, merge, or close a PR or issue, check CI status, or perform any GitHub operation from the terminal.
---

# GitHub CLI (gh)

## Safety
Merge, close, approve, request changes and comment only when the user explicitly asks. Restate the repo and the PR or issue number before you run the command. To open a PR, use `/commit-push-pr`.

## Gotchas
- **PR comments live in three endpoints.** Add `--paginate`, because the default is 30 items:
  ```bash
  gh api --paginate repos/{owner}/{repo}/issues/123/comments   # conversation comments
  gh api --paginate repos/{owner}/{repo}/pulls/123/reviews     # review summaries (approve/changes + body)
  gh api --paginate repos/{owner}/{repo}/pulls/123/comments    # inline review comments
  ```
  `gh api` fills `{owner}`/`{repo}` from the current repo.
- **Always pass `--body` or `--body-file`** to `gh pr comment`, `gh pr review`, `gh issue comment`, `gh pr create` and `gh issue create`. Without a body they prompt interactively and hang or fail in an agent shell.
- **`gh run watch` needs a run ID** when it isn't interactive:
  ```bash
  id=$(gh run list --branch "$(git branch --show-current)" -L1 --json databaseId -q '.[0].databaseId')
  gh run watch "$id" --exit-status
  # or, for a PR:
  gh pr checks 123 --watch
  ```
- **Get output you can parse** with `--json <fields> --jq <expr>`, and target another repo with `-R owner/repo`.
- **The rtk hook can change `--help` output** (for example `ok created`). Use `rtk proxy gh <cmd> --help` to read the real help.
