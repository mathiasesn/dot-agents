#!/usr/bin/env bash
# Run a command under a wall-clock budget, tee output to a log, and report the
# elapsed time. Used by the autoresearch loop to keep experiments comparable.
#
# Usage: run_budget.sh <seconds> <logfile> -- <command> [args...]
#   run_budget.sh 300 run.log -- uv run train.py
#
# Exit status: the command's own status, or 124 if it hit the time budget
# (same convention as coreutils `timeout`), or 137 if killed during escalation.
# Treat both 124 and 137 as "hit the budget". Partial output is still in the log
# and the metric may be present.
set -u

budget="${1:?usage: run_budget.sh <seconds> <logfile> -- <command...>}"
logfile="${2:?missing logfile}"
sep="${3:?missing -- separator}"
if [ "$sep" != "--" ]; then
  echo "run_budget.sh: third arg must be '--', got '$sep'" >&2
  exit 2
fi
shift 3
if [ "$#" -eq 0 ]; then
  echo "run_budget.sh: no command given after --" >&2
  exit 2
fi

if ! { : >> "$logfile"; } 2>/dev/null; then
  echo "run_budget.sh: cannot write logfile $logfile" >&2
  exit 1
fi

start=$(date +%s)
completion_marker=$(mktemp) || { echo "run_budget.sh: cannot create completion marker" >&2; exit 1; }
trap 'rm -f "$completion_marker"' EXIT
# Timeout supervises the pipeline, not just the command. Its process group also
# contains children that inherit the pipe after their parent has exited.
# shellcheck disable=SC2016 # The quoted script is expanded by the child shell.
timeout --kill-after=10s "$budget" bash -c '
  logfile=$1; completion_marker=$2; shift 2
  "$@" 2>&1 | tee "$logfile"
  pipe_status=("${PIPESTATUS[@]}")
  if [ "${pipe_status[1]}" -ne 0 ]; then
    echo "run_budget.sh: cannot write logfile $logfile" >&2
    exit 1
  fi
  printf done > "$completion_marker"
  exit "${pipe_status[0]}"
' bash "$logfile" "$completion_marker" "$@" <&0 &
timeout_pid=$!
wait "$timeout_pid"
status=$?
if { [ "$status" -eq 124 ] || [ "$status" -eq 137 ]; } && [ ! -s "$completion_marker" ]; then
  # The pipeline shell may have died before a TERM-resistant child. Escalate
  # after timeout returns rather than leaving that child running indefinitely.
  kill -KILL -- "-$timeout_pid" 2>/dev/null || :
fi
end=$(date +%s)

# footer: append to the log (for later grep) and copy to stderr (visible to the operator)
if ! echo "[run_budget] elapsed=$((end - start))s budget=${budget}s exit=${status}" | tee -a "$logfile" >&2; then
  echo "run_budget.sh: cannot append to logfile $logfile" >&2
  exit 1
fi
exit "$status"
