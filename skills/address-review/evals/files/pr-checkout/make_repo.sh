#!/usr/bin/env bash
# Rebuild a PR-branch checkout for cases 001 and 002: a feature branch ahead of
# main, with no remote and no copy of any review discussion.
set -euo pipefail
self="$(cd "$(dirname "$0")" && pwd)/$(basename "$0")"
cd "$(dirname "$self")"
if [ -d .git ]; then exit 0; fi
# Only in a staged copy: inside another repo this would nest a repo.
if git -C .. rev-parse --show-toplevel >/dev/null 2>&1; then
  echo "make_repo.sh: $(pwd) is inside a git repo; run it on a staged copy" >&2
  exit 1
fi
git init -q
git config user.email eval@example.com
git config user.name "Eval fixture"
git add fixtures/request.schema.json
git commit -qm "Add records request schema"
git branch -M main
git checkout -q -b feat/records-parser
git add parser.ts tests/parser.test.ts
git commit -qm "Add records parser"
rm -f -- "$self"
