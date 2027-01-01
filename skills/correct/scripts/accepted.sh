#!/usr/bin/env bash
# The accepted findings of this repo from the review log, oldest first.
# Tab-separated: category, repo, target, date, title. A row often names the repo
# without its owner, so the caller still checks that a target is from this repo.
set -euo pipefail

main=$(git worktree list --porcelain | sed -n '1{s/^worktree //;s|/\.bare$||;p;}')
repo=$(basename "$main" .git)
slug=$(gh repo view --json nameWithOwner -q .nameWithOwner 2>/dev/null) || slug=

# shellcheck disable=SC2016 # the $names are jq's
jq -rR --arg repo "$repo" --arg slug "$slug" '
  fromjson? | objects
  | ([.title, .finding] | map(strings | select(. != ""))[0]) as $title
  | select($title and (.decision == "applied" or .decision == "fix"))
  | select(.repo == $repo or ($slug != "" and .repo == $slug))
  | [.category, .repo, .target // .pr, .date // .ts, $title] | @tsv
' ~/.claude/review-log.jsonl
