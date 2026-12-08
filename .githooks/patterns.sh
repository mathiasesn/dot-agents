# shellcheck shell=bash
# Sourced by pre-commit and commit-msg. Sets PATTERN, an ERE of blocked content.
# Generic secret shapes live here; internal names (hosts, repos, companies) live in an
# untracked file so this public repo never lists them.
PATTERN='-----BEGIN [A-Z ]*PRIVATE KEY-----|ssh-(rsa|ed25519|dss) |github_pat_[A-Za-z0-9_]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|sk-(proj-[A-Za-z0-9_-]{20,}|ant-[A-Za-z0-9_-]{20,}|[A-Za-z0-9]{20,})|hf_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,}'

BLOCKLIST=""
if [ -n "${DOT_AGENTS_BLOCKLIST:-}" ]; then
  BLOCKLIST="$DOT_AGENTS_BLOCKLIST"
elif [ -r "$HOME/.config/dot-agents/blocked-patterns" ]; then
  BLOCKLIST="$HOME/.config/dot-agents/blocked-patterns"
else
  git_common_dir=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null || true)
  if [ -n "$git_common_dir" ] && [ -r "$git_common_dir/info/blocked-patterns" ]; then
    BLOCKLIST="$git_common_dir/info/blocked-patterns"
  else
    BLOCKLIST="$HOME/.config/dot-agents/blocked-patterns"
  fi
fi

if [ -r "$BLOCKLIST" ]; then
  while IFS= read -r line; do
    [ -n "$line" ] && [ "${line#\#}" = "$line" ] && PATTERN="$PATTERN|$line"
  done < "$BLOCKLIST"
elif [ "${DOT_AGENTS_ALLOW_NO_BLOCKLIST:-0}" = "1" ]; then
  echo "WARNING: $BLOCKLIST missing (DOT_AGENTS_ALLOW_NO_BLOCKLIST=1); only checking generic secret patterns" >&2
else
  echo "ERROR: $BLOCKLIST unreadable (and no .git/info/blocked-patterns mirror). Run ./sync.sh outside the sandbox or set DOT_AGENTS_ALLOW_NO_BLOCKLIST=1 on a fresh machine." >&2
  exit 1
fi
