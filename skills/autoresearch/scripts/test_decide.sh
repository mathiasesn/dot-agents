#!/usr/bin/env bash
set -u
script="$(dirname "$0")/decide.sh"
check() {
  local expected="$1" status="$2" actual rc
  shift 2
  actual=$(bash "$script" "$@"); rc=$?
  if [[ "$actual" != "$expected" || "$rc" != "$status" ]]; then
    printf 'expected %s/%s, got %s/%s for %s\n' "$expected" "$status" "$actual" "$rc" "$*" >&2
    return 1
  fi
}
check equal 1 max 0.910 0.911 0.001 || exit 1
check equal 1 max 0.910 0.909 0.001 || exit 1
check equal 1 min 0.910 0.911 0.001 || exit 1
check equal 1 min 0.910 0.909 0.001 || exit 1
check better 0 max 0.910 0.911000000000000000000000000001 1e-3 || exit 1
check worse 2 max 0.910 0.908999999999999999999999999999 1e-3 || exit 1
check equal 1 max 1e40 10000000000000000000000000000000000000001 1 || exit 1
check worse 2 min 1 nan 0 || exit 1
check better 0 min 1 .9 || exit 1
printf 'decision checks passed\n'
