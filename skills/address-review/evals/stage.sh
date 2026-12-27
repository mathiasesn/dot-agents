#!/usr/bin/env bash
# Usage: stage.sh <new directory>
# Copies this skill to <new directory>/address-review and adds the files it reads from ~/.claude, so the
# push cases can run in a container. Then: skillevaluator tier3 evaluate <new directory>/address-review
set -euo pipefail
skill="$(cd "$(dirname "$0")/.." && pwd)"
repo="$(cd "$skill/../.." && pwd)"
dest="$1/address-review"
if [ -e "$dest" ]; then
  echo "stage.sh: $dest already exists; pass a new directory" >&2
  exit 1
fi
mkdir -p "$1"
cp -R "$skill" "$dest"
deps="$dest/evals/files/push/deps"
rm -- "$deps/README.md"
mkdir -p "$deps/commands" "$deps/skills" "$deps/hooks"
cp "$repo/commands/orchestrate.md" "$deps/commands/"
cp "$repo/instructions/AGENTS.md" "$repo/instructions/REVIEW.md" "$deps/"
cp -R "$repo/agents" "$repo/workflows" "$deps/"
for name in address-review review-pr full-review triage-findings no-comments show-me; do
  mkdir "$deps/skills/$name"
  (cd "$repo/skills/$name" && tar -cf - --exclude=./evals --exclude=./tests .) | tar -xf - -C "$deps/skills/$name"
done
# These aren't in this repo. Without them the agent reports the gap and goes on, except that round.py won't
# check or post a draft without pr_post_guard.py and block-destructive-git.py, which it imports.
for f in TASK-CONTEXT.md hooks/pr_post_guard.py hooks/block-destructive-git.py; do
  if [ -f "$HOME/.claude/$f" ]; then cp "$HOME/.claude/$f" "$deps/$f"; else echo "stage.sh: no ~/.claude/$f, skipped" >&2; fi
done
echo "$dest"
