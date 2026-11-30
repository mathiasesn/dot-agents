#!/usr/bin/env bash
# Decide whether a new metric beats the best-so-far, given the optimization
# direction and a noise margin. Float-safe (awk), so the loop never depends on
# the agent doing floating-point arithmetic by hand across many iterations.
#
# Usage: decide.sh <min|max> <best> <new> [margin]
#   decide.sh min 1.2840 1.2715 0.0005   -> better
#   decide.sh min 1.2840 1.2841 0.0005   -> equal   (within margin)
#   decide.sh max 0.910  0.902  0.001    -> worse
#
# Prints exactly one word: better | equal | worse
# and mirrors it in the exit code: 0=better, 1=equal, 2=worse.
#   - "better": improved by MORE than the margin -> keep + commit.
#   - "equal":  within +/- margin (noise) -> keep ONLY if it also simplifies
#               code (the simplicity bias), else revert.
#   - "worse":  regressed by more than the margin -> revert.
# An empty or non-numeric <new> (no metric extracted, or nan/inf) is always "worse".
set -u

dir="${1:?usage: decide.sh <min|max> <best> <new> [margin]}"
best="${2:?missing best metric}"
new="${3-}"
margin="${4:-0}"

case "$dir" in min|max) ;; *) echo "decide.sh: direction must be min|max, got '$dir'" >&2; exit 3 ;; esac

num='^[-+]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][-+]?[0-9]+)?$'
[[ $best =~ $num ]] || { echo "decide.sh: best must be numeric, got '$best'" >&2; exit 3; }
[[ $margin =~ $num ]] || { echo "decide.sh: margin must be numeric, got '$margin'" >&2; exit 3; }

# Failed iteration (no metric, or nan/inf from a diverged run) counts as worse,
# so the loop reverts and moves on. awk would otherwise treat these as numbers.
[[ $new =~ $num ]] || { echo worse; exit 2; }

awk -v dir="$dir" -v best="$best" -v new="$new" -v m="$margin" 'BEGIN {
  # "imp" is the improvement measured in the good direction (always: bigger = better).
  if (dir == "min") imp = best - new; else imp = new - best;
  if      (imp >  m) { print "better"; ex = 0 }
  else if (imp < -m) { print "worse";  ex = 2 }
  else               { print "equal";  ex = 1 }
  exit ex
}'
