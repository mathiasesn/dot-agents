#!/usr/bin/env bash
# Usage: doctor.sh <out-file>  — saves the /skill-doctor report and prints the target skills' rows.
set -euo pipefail
claude -p "/skill-doctor" < /dev/null > "$1"
grep -E '^\s+(\S+:)?(plan-task|orchestrate|full-review|triage-findings|show-me|ship-spec|review-pr|address-review)\s' "$1"
