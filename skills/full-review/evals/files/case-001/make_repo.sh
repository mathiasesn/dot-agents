#!/usr/bin/env bash
# Builds /workspace/repo: one commit with the original billing.py, then the change left uncommitted.
set -euo pipefail
src="$(cd "$(dirname "$0")" && pwd)"
dest="${1:-/workspace/repo}"
if [ -e "$dest/.git" ]; then
  echo "make_repo.sh: $dest already has a repo; pass a new destination" >&2
  exit 1
fi
mkdir -p "$dest"
cp -R "$src/base/." "$dest/"
cd "$dest"
git init -q
git -c user.name=eval -c user.email=eval@example.invalid add -A
git -c user.name=eval -c user.email=eval@example.invalid commit -qm "billing: split invoices into equal parts"
cp -R "$src/change/." .
echo "repo ready at $dest"
