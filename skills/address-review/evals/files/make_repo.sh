#!/usr/bin/env bash
# Rebuild the address-review fixture's git history in place. The eval harness
# stages this directory into /workspace/input; run this once before the case.
set -euo pipefail
cd "$(dirname "$0")"
if [ -d .git ]; then exit 0; fi
git init -q
git config user.email eval@example.com
git config user.name "Eval fixture"
git add fixtures/request.schema.json legacy/exporter.ts
git commit -qm "Add records request schema and legacy exporter"
git branch -M main
git checkout -q -b feat/records-parser
git add PR-description.md parser.ts review-notes.md tests/parser.test.ts
git commit -qm "Refresh PR description with evidence"
rm -f -- "$0"
