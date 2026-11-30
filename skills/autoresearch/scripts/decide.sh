#!/usr/bin/env bash
# Decide whether a new metric beats the best-so-far, given the optimization
# direction and a noise margin. Uses Python 3 exact rational arithmetic, so the
# loop never depends on floating-point rounding or hand arithmetic.
#
# Usage: decide.sh <min|max> <best> <new> [margin]
#   decide.sh min 1.2840 1.2715 0.0005   -> better
#   decide.sh min 1.2840 1.2841 0.0005   -> equal   (within margin)
#   decide.sh max 0.910  0.902  0.001    -> worse
#
# Prints exactly one word: better | equal | worse
# and mirrors it in the exit code: 0=better, 1=equal, 2=worse; 3=usage error.
#   - "better": improved by MORE than the margin -> keep + commit.
#   - "equal":  within +/- margin (noise) -> keep ONLY if it also simplifies
#               code (the simplicity bias), else revert.
#   - "worse":  regressed by more than the margin -> revert.
# An empty or non-numeric <new> (no metric extracted, or nan/inf) is always "worse".
set -u

if [ "$#" -lt 2 ]; then echo "usage: decide.sh <min|max> <best> <new> [margin]" >&2; exit 3; fi
dir="$1"
best="$2"
new="${3-}"
margin="${4:-0}"

case "$dir" in min|max) ;; *) echo "decide.sh: direction must be min|max, got '$dir'" >&2; exit 3 ;; esac

num='^[-+]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][-+]?[0-9]+)?$'
[[ $best =~ $num ]] || { echo "decide.sh: best must be numeric, got '$best'" >&2; exit 3; }
[[ $margin =~ $num && $margin != -* ]] || { echo "decide.sh: margin must be a number >= 0, got '$margin'" >&2; exit 3; }

# Failed iteration (no metric, or nan/inf from a diverged run) counts as worse,
# so the loop reverts and moves on.
[[ $new =~ $num ]] || { echo worse; exit 2; }

python3 - "$dir" "$best" "$new" "$margin" <<'PY'
import sys
from fractions import Fraction

direction, best, new, margin = sys.argv[1:]
best, new, margin = map(Fraction, (best, new, margin))
improvement = best - new if direction == "min" else new - best
if improvement > margin:
    print("better")
    sys.exit(0)
if improvement < -margin:
    print("worse")
    sys.exit(2)
print("equal")
sys.exit(1)
PY
