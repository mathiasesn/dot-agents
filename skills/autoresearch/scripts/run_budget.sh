#!/usr/bin/env bash
# Run a command under a wall-clock budget, tee output to a log, and report the
# elapsed time. Used by the autoresearch loop to keep experiments comparable.
#
# Usage: run_budget.sh <seconds> <logfile> -- <command> [args...]
#   run_budget.sh 300 run.log -- uv run train.py
#
# Exit status: the command's own status, or 124 if it hit the time budget
# (same convention as coreutils `timeout`), or 137 if it also ignored SIGTERM and
# was killed after the 10s grace period. Treat both 124 and 137 as "hit the budget". A timeout is not a failure of the
# harness — partial output is still in the log and the metric may be present.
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
# --kill-after gives a SIGKILL grace period if the command ignores SIGTERM.
timeout --kill-after=10s "$budget" "$@" 2>&1 | tee "$logfile"
pipe_status=("${PIPESTATUS[@]}")
status="${pipe_status[0]}"
log_status="${pipe_status[1]:-0}"
if [ "$log_status" -ne 0 ]; then
  echo "run_budget.sh: cannot write logfile $logfile" >&2
  exit 1
fi
end=$(date +%s)

# footer: append to the log (for later grep) and copy to stderr (visible to the operator)
if ! echo "[run_budget] elapsed=$((end - start))s budget=${budget}s exit=${status}" | tee -a "$logfile" >&2; then
  echo "run_budget.sh: cannot append to logfile $logfile" >&2
  exit 1
fi
exit "$status"
