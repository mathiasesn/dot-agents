#!/usr/bin/env bash
# Run the deterministic local/CI checks for dot-agents: all of them, or only the named groups.
# CI runs each group on its own machine.
set -euo pipefail

cd "$(dirname "$0")/.."

groups=(lint sync skills orchestrate evals ship-spec-1 ship-spec-2)

uv_py() {
  env -u VIRTUAL_ENV -u CONDA_PREFIX uv python find --system --no-config --no-project '>=3.11' 2>/dev/null ||
    env -u VIRTUAL_ENV -u CONDA_PREFIX uv run --directory / --no-config --no-project --python '>=3.11' python -c 'import sys; print(sys.executable)'
}

run_py() {
  if command -v uv >/dev/null; then
    local py
    py=$(uv_py) && [ -n "$py" ] || return
    env -u VIRTUAL_ENV -u CONDA_PREFIX "$py" "$@"
  else
    python3 "$@"
  fi
}

check_lint() {
  echo "==> ruff"
  ruff check .

  echo "==> shellcheck"
  mapfile -t sh_files < <(
    find skills scripts -type f -name '*.sh' ! -path 'skills/*/evals/files/*' | sort
  )
  shellcheck -x -P .githooks .githooks/pre-commit .githooks/pre-push .githooks/commit-msg .githooks/patterns.sh sync.sh "${sh_files[@]}"

  echo "==> mistakes that reviews kept finding"
  run_py scripts/lint_repo.py

  echo "==> manual-only skills"
  # Codex ignores disable-model-invocation, so it needs its own setting.
  for skill_md in skills/*/SKILL.md; do
    policy="$(dirname "$skill_md")/agents/openai.yaml"
    if ! grep -q '^disable-model-invocation: true' "$skill_md"; then
      if grep -qsE '^[[:space:]]+allow_implicit_invocation: false' "$policy"; then
        echo "ERROR: Claude Code can start $skill_md, but Codex can't. Remove allow_implicit_invocation from $policy, or add disable-model-invocation: true to the skill" >&2
        exit 1
      fi
      continue
    fi
    if ! grep -qsE '^[[:space:]]+allow_implicit_invocation: false' "$policy"; then
      echo "ERROR: $skill_md is manual-only, but Codex can still start it. Add $policy with:" >&2
      printf 'policy:\n  allow_implicit_invocation: false\n' >&2
      exit 1
    fi
  done

  echo "==> paths to our own files"
  # A moved skill or command leaves instructions that point at nothing.
  dangling="$(grep -rnoE '[~]/\.claude/(skills|commands|agents|workflows)/[A-Za-z0-9_./-]+' \
      README.md skills commands agents instructions workflows --include='*.md' --include='*.js' --exclude-dir=evals |
    while IFS= read -r hit; do
      hit="${hit%.}" # the full stop of a sentence
      case "$hit" in
        *.md | *.py | *.sh | *.js) [ -e "${hit##*\~/.claude/}" ] || echo "$hit" ;;
      esac
    done)"
  if [ -n "$dangling" ]; then
    printf 'ERROR: these paths are not in this repo:\n%s\n' "$dangling" >&2
    exit 1
  fi

  echo "==> legacy prompt-compression rules"
  markdown_gap='[*_]*\s+[*_]*'
  directive="(?:sacrific(?:e|es|ing)${markdown_gap}grammar|(?:drop|omit)(?:s|ping|ting)?[*_]*:?$markdown_gap(?:(?:the|all)$markdown_gap)*articles|telegraphic$markdown_gap(?:fragments?|style)|like${markdown_gap}a${markdown_gap}caveman|caveman[*_]*[\s-]+[*_]*(?:mode|style|speak|english))(?!_?[a-z0-9])"
  negation="(?<![a-z0-9])(?:never|no|not|cannot|without|avoid|instead\s+of|rather\s+than|[a-z]+n(?:'|’)t)(?![a-z0-9])"
  dot_inside_word="\.(?=\w)(?![*_]*(?=(?-i:[A-Z]))$directive)"
  dot_after_abbreviation="(?<=e\.g|i\.e|etc)\.(?!$markdown_gap(?=(?-i:[A-Z]))$directive)"
  rest_of_sentence="(?:[^.;:!?]|$dot_inside_word|$dot_after_abbreviation)*"
  compression="$(grep -arniP "$negation$rest_of_sentence$directive(*SKIP)(*FAIL)|(?<![a-z0-9])(?<![a-z0-9]_)$directive" \
      instructions skills commands agents --include='*.md' --exclude-dir=evals || [ $? -eq 1 ])"
  if [ -n "$compression" ]; then
    printf 'ERROR: remove these grammar-breaking compression rules (they hurt readability on newer models); prefer plain sentences and cut filler instead (if the rule forbids this, put its "never" or "avoid" on the same line):\n%s\n' "$compression" >&2
    exit 1
  fi

  # A group that CI doesn't list would never run there.
  echo "==> CI runs every group"
  for group in "${groups[@]}"; do
    if ! grep -qx " *- $group" .github/workflows/check.yml; then
      echo "ERROR: add the group $group to the matrix in .github/workflows/check.yml" >&2
      exit 1
    fi
  done

  if command -v skillevaluator >/dev/null; then
    echo "==> skillevaluator (offline tier1)"
    export SKILLEVALUATOR_SCHEMA_ALLOWED_DIRS=LICENSE # accepts file names too
    se_out=$(mktemp -d)
    out=$(mktemp)
    trap 'rm -rf "$se_out" "$out"' EXIT
    failed=0
    shopt -s dotglob
    for skill_dir in skills/*; do
      [ -f "$skill_dir/SKILL.md" ] || continue
      if ! skillevaluator tier1 "$skill_dir" --no-llm -r cli -o "$se_out" \
        --checks schema,version,pii,license,unicode,quality,lint,dependency >"$out" 2>&1; then
        cat "$out" >&2
        echo "ERROR: skillevaluator tier1 failed for $skill_dir" >&2
        failed=1
      elif [ "${REQUIRE_SKILLEVALUATOR:-0}" = "1" ]; then
        echo "PASS: skillevaluator tier1 $skill_dir"
      fi
    done
    shopt -u dotglob
    [ "$failed" -eq 0 ] || exit 1
  elif [ "${REQUIRE_SKILLEVALUATOR:-0}" = "1" ]; then
    echo "ERROR: skillevaluator not found on PATH" >&2
    exit 1
  else
    echo "WARNING: skillevaluator not found on PATH; skipping offline skill checks" >&2
  fi
}

check_sync() {
  echo "==> sync and hook tests, in four parallel parts"
  local pids=() failed=0
  for part in 1 2 3 4; do
    export SHARD="$part/4"
    run_py scripts/test_sync.py &
    pids+=("$!")
  done
  unset SHARD
  for pid in "${pids[@]}"; do
    wait "$pid" || failed=1
  done
  [ "$failed" -eq 0 ] || exit 1
}

check_skills() {
  echo "==> unit tests"
  run_py -I scripts/test_verification_changes.py
  run_py skills/correct/scripts/test_accepted.py
  run_py scripts/test_lint_repo.py
  run_py skills/retro/scripts/test_mine_sessions.py
  run_py skills/recall/scripts/test_recall.py
  run_py skills/prs/scripts/test_prs.py
  run_py skills/learn-from-prs/scripts/test_dump.py
  run_py skills/review-pr/scripts/test_snapshot.py
  run_py skills/address-review/scripts/test_round.py
  run_py skills/plan-task/scripts/test_plan.py
}

check_orchestrate() {
  echo "==> orchestrate tests"
  if command -v uv >/dev/null; then
    local py
    py=$(uv_py) && [ -n "$py" ] || return
    env -u VIRTUAL_ENV -u CONDA_PREFIX uv run -q --directory / --no-config --python "$py" --script "$PWD/skills/orchestrate/scripts/test_orch.py"
  else
    echo "WARNING: uv not found on PATH; skipping test_orch.py, which needs pyyaml" >&2
  fi
}

check_evals() {
  echo "==> fanout harness"
  node skills/full-review/tests/fanout-harness.mjs workflows/full-review-fanout.js

  echo "==> OpenCode plugin"
  node --test scripts/test_claude_compat.mjs

  echo "==> diagnose eval cases"
  run_py skills/diagnose/evals/tests/check_cases.py

  echo "==> eval runner proxy"
  run_py evals/runner/test_proxy.py

  echo "==> eval runner guards"
  run_py evals/runner/test_guards.py
}

check_ship_spec() { # check_ship_spec <part>/<parts>
  echo "==> ship-spec fixture/grader checks, part $1"
  export SHARD="$1"
  if command -v uv >/dev/null; then
    local py
    py=$(uv_py) && [ -n "$py" ] || return
    # The eval runs orch.py offline, directly and through orch.sh, which can pick another Python.
    # Each Python needs its own build of the dependencies in uv's cache first.
    env -u VIRTUAL_ENV -u CONDA_PREFIX uv run -q --directory / --no-config --script "$PWD/skills/orchestrate/scripts/orch.py" --help >/dev/null
    skills/orchestrate/scripts/orch.sh --help >/dev/null
    env -u VIRTUAL_ENV -u CONDA_PREFIX uv run --offline --directory / --no-config --no-project --python "$py" python -I "$PWD/evals/ship-spec/tests/check_cases.py"
  else
    python3 -I evals/ship-spec/tests/check_cases.py
  fi
  unset SHARD
}

[ "$#" -gt 0 ] || set -- "${groups[@]}"
for group in "$@"; do
  case "$group" in
    lint) check_lint ;;
    sync) check_sync ;;
    skills) check_skills ;;
    orchestrate) check_orchestrate ;;
    evals) check_evals ;;
    ship-spec-1) check_ship_spec 1/2 ;;
    ship-spec-2) check_ship_spec 2/2 ;;
    *)
      echo "ERROR: no group $group; the groups are: ${groups[*]}" >&2
      exit 2
      ;;
  esac
done

echo "All checks passed."
