#!/usr/bin/env bash
set -u
script="$(dirname "$0")/run_budget.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

bash "$script" 3 "$tmp/log" -- sh -c 'printf "out\n"; printf "err\n" >&2; exit 7' >"$tmp/out" 2>"$tmp/footer"
status=$?
[[ $status == 7 ]] && grep -qx out "$tmp/log" && grep -qx err "$tmp/log" && grep -qx out "$tmp/out" && grep -q 'exit=7' "$tmp/footer" || exit 1
printf 'ok\n' | bash "$script" 3 "$tmp/log" -- sh -c 'read -r line; printf "%s\n" "$line"' >"$tmp/out" 2>"$tmp/footer" || exit 1
grep -qx ok "$tmp/log" || exit 1
if [[ -e /dev/full ]]; then
  bash "$script" 3 /dev/full -- printf 'output\n' >"$tmp/out" 2>"$tmp/footer"
  status=$?
  [[ $status == 1 ]] && grep -q 'cannot write logfile' "$tmp/footer" || exit 1
fi
# A command can return 124 itself; that is not a deadline and must not kill its child.
bash "$script" 3 "$tmp/log" -- sh -c 'sleep 5 >/dev/null 2>&1 & printf "%s\n" "$!" > "$1"; exit 124' sh "$tmp/pid" >"$tmp/out" 2>"$tmp/footer"
status=$?
pid=$(<"$tmp/pid")
if [[ $status != 124 ]] || ! kill -0 "$pid" 2>/dev/null; then
  kill -KILL "$pid" 2>/dev/null || :
  exit 1
fi
kill -KILL "$pid"
bash "$script" 1 "$tmp/log" -- sh -c 'trap "" TERM; sleep 20 & printf "%s\n" "$!" > "$1"; wait' sh "$tmp/pid" >"$tmp/out" 2>"$tmp/footer"
status=$?
[[ $status == 124 || $status == 137 ]] || exit 1
pid=$(<"$tmp/pid")
# A killed orphan can remain as a zombie until the container's init reaps it.
state=$(ps -o stat= -p "$pid" 2>/dev/null || :)
[[ -z "$state" || "$state" == Z* ]] || { kill -KILL "$pid"; exit 1; }
printf 'budget checks passed\n'
