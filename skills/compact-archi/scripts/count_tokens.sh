#!/usr/bin/env bash
# Rough token-count estimate for a Markdown file, using a ~4 chars/token
# heuristic (no external dependencies / tokenizer required). Good enough
# to gauge whether ARCHI.md is in a healthy size range, not for billing.
# The size target comes from the header stamp's "Target: lean|standard|thorough"
# (written by create-archi); files without one are judged as standard.
#
# Usage: count_tokens.sh <path/to/ARCHI.md>

set -euo pipefail

if [ $# -lt 1 ]; then
    echo "usage: count_tokens.sh <path/to/file.md>" >&2
    exit 64
fi

FILE="$1"

if [ ! -f "$FILE" ]; then
    echo "error: file not found: $FILE" >&2
    exit 1
fi

CHARS=$(wc -m < "$FILE" | tr -d ' ')
WORDS=$(wc -w < "$FILE" | tr -d ' ')
LINES=$(wc -l < "$FILE" | tr -d ' ')

# ~4 characters per token is a widely-used rough approximation for
# English/Markdown text. Good enough to flag "too big", not exact.
EST_TOKENS=$(( CHARS / 4 ))

echo "file:            $FILE"
echo "lines:           $LINES"
echo "words:           $WORDS"
echo "characters:      $CHARS"
echo "estimated tokens: ~$EST_TOKENS  (chars/4 heuristic)"

TARGET=$(head -n 10 "$FILE" | grep -oE 'Target: (lean|standard|thorough)' | head -n 1 | cut -d' ' -f2 || true)
case "${TARGET:-standard}" in
    lean)     MIN=5000;  MAX=8000;  CEIL=10000 ;;
    thorough) MIN=15000; MAX=20000; CEIL=20000 ;;
    *)        MIN=10000; MAX=15000; CEIL=20000; TARGET=${TARGET:-"standard (default, no Target: in header)"} ;;
esac
RANGE="~$((MIN / 1000))-$((MAX / 1000))k"

echo "target:          $TARGET ($RANGE, ceiling ~$((CEIL / 1000))k)"
if [ "$EST_TOKENS" -gt "$CEIL" ]; then
    echo "status:          OVER the ~$((CEIL / 1000))k hard ceiling — compaction recommended"
elif [ "$EST_TOKENS" -gt "$MAX" ]; then
    echo "status:          above the $RANGE target range — consider compacting"
elif [ "$EST_TOKENS" -lt "$MIN" ]; then
    echo "status:          BELOW the $RANGE target range — check it is complete, not truncated"
else
    echo "status:          within healthy range ($RANGE target)"
fi
