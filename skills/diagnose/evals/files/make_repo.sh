#!/usr/bin/env bash
# make_repo.sh <case-dir> <dest>: build the case's git repo at <dest>.
# Each directory in <case-dir>/steps becomes one commit, in name order; <case-dir>/wip is left uncommitted.
set -euo pipefail
src="$(cd "$1" && pwd)"
dest="$2"
if [ -e "$dest" ]; then
  echo "make_repo.sh: $dest already exists; pass a new destination" >&2
  exit 1
fi
mkdir -p "$dest"
cd "$dest"
git init -q -b main
echo '__pycache__/' >> .git/info/exclude
for step in "$src"/steps/*/; do
  name="$(basename "$step")"
  message="${name#*-}"
  cp -R "$step." .
  git add -A
  git -c user.name=eval -c user.email=eval@example.invalid -c core.hooksPath=/dev/null commit -qm "${message//-/ }"
done
if [ -d "$src/wip" ]; then
  cp -R "$src/wip/." .
fi
echo "repo ready at $dest"
