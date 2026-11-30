# shellcheck shell=bash
# Sourced by pre-commit and commit-msg. Sets PATTERN, an ERE of blocked content.
# Generic secret shapes live here; internal names (hosts, repos, companies) live in an
# untracked file so this public repo never lists them.
BLOCKLIST="${DOT_AGENTS_BLOCKLIST:-$HOME/.config/dot-agents/blocked-patterns}"
PATTERN='-----BEGIN [A-Z ]*PRIVATE KEY-----|ssh-(rsa|ed25519|dss) |github_pat_[A-Za-z0-9_]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|sk-(proj-[A-Za-z0-9_-]{20,}|ant-[A-Za-z0-9_-]{20,}|[A-Za-z0-9]{20,})|hf_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,}'
if [ -r "$BLOCKLIST" ]; then
  while IFS= read -r line; do
    [ -n "$line" ] && [ "${line#\#}" = "$line" ] && PATTERN="$PATTERN|$line"
  done < "$BLOCKLIST"
else
  echo "WARNING: $BLOCKLIST missing; only checking generic secret patterns" >&2
fi
