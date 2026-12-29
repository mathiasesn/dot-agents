# shellcheck shell=bash
# Sourced by pre-commit, commit-msg and pre-push. Sets PATTERN, an ERE of blocked content.
# Generic secret shapes live here; internal names (hosts, repos, companies) live in an
# untracked file so this public repo never lists them.
PATTERN='-----BEGIN [A-Z ]*PRIVATE KEY( BLOCK)?-----|PuTTY-User-Key-File-[0-9]+: (ssh|ecdsa)-|ssh-(rsa|ed25519|dss) |github_pat_[A-Za-z0-9_]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|sk-(proj-[A-Za-z0-9_-]{20,}|ant-[A-Za-z0-9_-]{20,}|[A-Za-z0-9]{20,})|hf_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,}'

# Reads `git diff -U0` or `git log -p --cc -U0` output as text and prints every added line inside a hunk,
# including content that starts with '+' and NUL-containing binary content. A merge's hunk header has one
# '@' more per extra parent, and a line added by the merge itself has a '+' for each parent.
added_lines() {
  awk '/^diff --/{n=0} /^@@+ /{match($0, /^@+/); n=RLENGTH-1; plus=substr($0, 1, n); gsub(/@/, "+", plus); next}
    n && substr($0, 1, n) == plus {sub(/\r$/, ""); print substr($0, n + 1)}'
}
# A grep that fails must not read as "no match".
has_match() {
  local rc=0
  grep -aEiq -e "$PATTERN" "$1" || rc=$?
  if [ "$rc" -gt 1 ]; then
    echo "ERROR: searching for blocked patterns failed (grep exit $rc)" >&2
    exit 1
  fi
  return "$rc"
}
# Settings and drivers of the user must not change what git prints for a scan.
# shellcheck disable=SC2034 # used by the hooks that source this file
DIFF_OPTS=(-U0 --text --no-color --no-ext-diff --no-textconv --submodule=short)

git_common_dir=$(git rev-parse --git-common-dir 2>/dev/null || true)
mirror="${git_common_dir:+$git_common_dir/info/blocked-patterns}"
BLOCKLIST=""
if [ -n "${DOT_AGENTS_BLOCKLIST:-}" ]; then
  BLOCKLIST="$DOT_AGENTS_BLOCKLIST"
# A file without names counts as missing: a sandbox can mask it with /dev/null.
elif LC_ALL=C grep -q $'^[^#\r]' "$HOME/.config/dot-agents/blocked-patterns" 2>/dev/null; then
  BLOCKLIST="$HOME/.config/dot-agents/blocked-patterns"
  # Keep the mirror that sync.sh made up to date, for sandboxes that hide the home file.
  if [ -f "$mirror" ] && ! cmp -s "$BLOCKLIST" "$mirror"; then
    if new=$(mktemp "$mirror.XXXXXX" 2>/dev/null); then
      { cat "$BLOCKLIST" > "$new" && mv -f "$new" "$mirror"; } 2>/dev/null || rm -f "$new"
    fi
  fi
elif [ -r "$mirror" ]; then
  BLOCKLIST="$mirror"
else
  BLOCKLIST="$HOME/.config/dot-agents/blocked-patterns"
fi

# Read it once, because it can be a pipe.
lines=$(cat "$BLOCKLIST" 2>/dev/null) || true
case "$lines" in
  $'\xff\xfe'* | $'\xfe\xff'*)
    echo "ERROR: $BLOCKLIST is saved as UTF-16, so nothing can be checked. Save it as UTF-8." >&2
    exit 1
    ;;
esac
n=0
names=0
while IFS= read -r line; do
  n=$((n + 1))
  line="${line%$'\r'}"
  if [ "$n" -eq 1 ]; then line="${line#$'\xef\xbb\xbf'}"; fi
  if [ -z "$line" ] || [ "${line#\#}" != "$line" ]; then continue; fi
  rc=0
  grep -Eq -e "$line" /dev/null 2>/dev/null || rc=$?
  # A backreference would point at a group of another line once the lines are joined.
  if [ "$rc" -gt 1 ] || [[ $line == *\\[1-9]* ]]; then
    echo "ERROR: line $n of $BLOCKLIST is not a valid extended regex, or has a backreference, so nothing can be checked. Fix it and try again." >&2
    exit 1
  fi
  names=$((names + 1))
  PATTERN="$PATTERN|$line"
done <<<"$lines"
if [ "$names" -eq 0 ]; then
  if [ "${DOT_AGENTS_ALLOW_NO_BLOCKLIST:-0}" != "1" ]; then
    echo "ERROR: $BLOCKLIST unreadable or empty (and no .git/info/blocked-patterns mirror). Run ./sync.sh outside the sandbox or set DOT_AGENTS_ALLOW_NO_BLOCKLIST=1 on a fresh machine." >&2
    exit 1
  fi
  echo "WARNING: $BLOCKLIST missing or empty (DOT_AGENTS_ALLOW_NO_BLOCKLIST=1); only checking generic secret patterns" >&2
fi
