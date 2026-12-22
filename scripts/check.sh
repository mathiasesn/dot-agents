#!/usr/bin/env bash
# Run all deterministic local/CI checks for dot-agents.
set -euo pipefail

cd "$(dirname "$0")/.."

run_py() {
  if command -v uv >/dev/null; then
    uv run -q --no-project --python '>=3.11' python "$@"
  else
    python3 "$@"
  fi
}

echo "==> ruff"
ruff check .

echo "==> shellcheck"
mapfile -t sh_files < <(
  find skills scripts -type f -name '*.sh' ! -path 'skills/*/evals/files/*' | sort
)
shellcheck -x -P .githooks .githooks/pre-commit .githooks/commit-msg .githooks/patterns.sh sync.sh "${sh_files[@]}"

echo "==> unit tests"
run_py scripts/test_sync.py
run_py skills/prs/scripts/test_prs.py
run_py skills/learn-from-prs/scripts/test_dump.py

echo "==> fanout harness"
node skills/full-review/tests/fanout-harness.mjs workflows/full-review-fanout.js

echo "==> diagnose eval cases"
run_py skills/diagnose/evals/tests/check_cases.py

if command -v skillevaluator >/dev/null; then
  echo "==> skillevaluator (offline tier1)"
  se_out=$(mktemp -d)
  out=$(mktemp)
  trap 'rm -rf "$se_out" "$out"' EXIT
  failed=0
  for skill_dir in skills/*; do
    [ -f "$skill_dir/SKILL.md" ] || continue
    if ! skillevaluator tier1 "$skill_dir" --no-llm -r cli -o "$se_out" \
      --checks schema,version,pii,license,unicode,quality,lint,dependency >"$out" 2>&1; then
      cat "$out" >&2
      echo "ERROR: skillevaluator tier1 failed for $skill_dir" >&2
      failed=1
    fi
  done
  [ "$failed" -eq 0 ] || exit 1
elif [ "${REQUIRE_SKILLEVALUATOR:-0}" = "1" ]; then
  echo "ERROR: skillevaluator not found on PATH" >&2
  exit 1
else
  echo "WARNING: skillevaluator not found on PATH; skipping offline skill checks" >&2
fi

echo "All checks passed."
