#!/usr/bin/env bash
# Generalized session wrapper around `codex exec`, used by the codex-cli
# skill to delegate tasks, run reviews, or ask questions with a persistent,
# resumable thread per "target" (a plan path, a topic label, a branch name —
# any string that identifies what the session is about).
#
# Subcommands:
#   start   --state-dir <dir> [--sandbox <policy>] [--model <m>] [--effort <e>]
#           [--skip-git-repo-check] <target> "<prompt>"
#   resume  --state-dir <dir> [--sandbox <policy>] [--model <m>] [--effort <e>]
#           [--skip-git-repo-check] <target> "<followup prompt>"
#   show    --state-dir <dir> <target>
#   reset   --state-dir <dir> <target>
#
# State is stored under <state-dir>/<key>.{thread,last.txt,events.ndjson},
# where <key> is the sanitized target plus a short checksum of the original
# (so distinct targets can never collide after sanitization).
#
# Exit codes: 0 success, 1 codex/parse failure, 2 "already exists" (start
# only — use resume or reset), 64 usage error.

set -euo pipefail

usage() {
    cat >&2 <<'EOF'
usage:
  codex_session.sh start  --state-dir DIR [--sandbox read-only|workspace-write|danger-full-access]
                           [--model MODEL] [--effort EFFORT] [--skip-git-repo-check]
                           <target> "<prompt>"
  codex_session.sh resume --state-dir DIR [--sandbox read-only|workspace-write|danger-full-access]
                           [--model MODEL] [--effort EFFORT] [--skip-git-repo-check]
                           <target> "<followup prompt>"
  codex_session.sh show   --state-dir DIR <target>
  codex_session.sh reset  --state-dir DIR <target>

Flags go before <target>. Quote the prompt — it must be a single argument; a prompt
that starts with "-" works as is (everything after <target> is positional).
EOF
    exit 64
}

[ $# -ge 1 ] || usage
SUBCOMMAND="$1"; shift

STATE_DIR=""
SANDBOX="read-only"
MODEL=""
EFFORT=""
SKIP_GIT_CHECK=""

need_value() { [ $# -ge 2 ] || { echo "error: $1 needs a value" >&2; exit 64; }; }
while [ $# -gt 0 ]; do
    case "$1" in
        --state-dir) need_value "$@"; STATE_DIR="$2"; shift 2 ;;
        --sandbox) need_value "$@"; SANDBOX="$2"; shift 2 ;;
        --model) need_value "$@"; MODEL="$2"; shift 2 ;;
        --effort) need_value "$@"; EFFORT="$2"; shift 2 ;;
        --skip-git-repo-check) SKIP_GIT_CHECK=1; shift ;;
        --) shift; break ;;
        -*) echo "error: unknown flag: $1" >&2; exit 64 ;;
        *) break ;;  # <target>: everything from here on is positional
    esac
done
ARGS=("$@")

# Fail fast on missing dependencies and bad values — cheaper than a failed
# (or worse, half-completed) codex run.
command -v codex >/dev/null 2>&1 || { echo "error: 'codex' not found on PATH — install it first (see the skill's Step 0)" >&2; exit 1; }
command -v jq >/dev/null 2>&1 || { echo "error: 'jq' is required to parse codex --json events" >&2; exit 1; }
case "$SANDBOX" in
    read-only|workspace-write|danger-full-access) ;;
    *) echo "error: invalid --sandbox value: $SANDBOX" >&2; exit 64 ;;
esac

[ -n "$STATE_DIR" ] || { echo "error: --state-dir is required" >&2; exit 64; }
mkdir -p "$STATE_DIR"

[ ${#ARGS[@]} -ge 1 ] || usage
if [ ${#ARGS[@]} -gt 2 ]; then
    echo "error: too many positional arguments — did you forget to quote the prompt?" >&2
    exit 64
fi
TARGET="${ARGS[0]}"
PROMPT="${ARGS[1]:-}"

# Map the target to a filesystem-safe key: real paths resolve to absolute
# paths first (so the same file always maps to the same key regardless of
# cwd); free-form labels (topic names, branch names) are sanitized in place.
# A short checksum of the original target is appended so that distinct
# targets that sanitize to the same string (e.g. "topic a" vs "topic_a")
# can never collide.
target_key() {
    local t="$1" resolved sanitized sum
    if [ -e "$t" ]; then
        resolved="$(realpath -- "$t" 2>/dev/null || readlink -f -- "$t")"
    else
        resolved="$t"
    fi
    sanitized="$(printf '%s' "$resolved" | sed 's|^/||; s|/|__|g; s|[^A-Za-z0-9._-]|_|g' | cut -c1-120)"
    sum="$(printf '%s' "$resolved" | cksum | cut -d' ' -f1)"
    printf '%s-%s' "$sanitized" "$sum"
}

KEY="$(target_key "$TARGET")"
THREAD_FILE="$STATE_DIR/$KEY.thread"
LAST_FILE="$STATE_DIR/$KEY.last.txt"
EVENTS_FILE="$STATE_DIR/$KEY.events.ndjson"

# Flags shared by start and resume. They are placed BEFORE the `resume`
# subcommand on resume calls: `codex exec <flags> resume <id> <prompt>` is
# the documented form, and --sandbox (exec-level only) is not accepted after
# `resume`.
EXEC_FLAGS=(--json --sandbox "$SANDBOX" --color never)
[ -n "$SKIP_GIT_CHECK" ] && EXEC_FLAGS+=(--skip-git-repo-check)
[ -n "$MODEL" ] && EXEC_FLAGS+=(-c "model=$MODEL")
[ -n "$EFFORT" ] && EXEC_FLAGS+=(-c "model_reasoning_effort=$EFFORT")

case "$SUBCOMMAND" in

    start)
        [ -n "$PROMPT" ] || { echo "error: a prompt is required for start" >&2; exit 64; }
        if [ -f "$THREAD_FILE" ]; then
            echo "error: a session already exists for '$TARGET'" >&2
            echo "       thread id: $(cat "$THREAD_FILE")" >&2
            echo "       use 'resume' to continue it, or 'reset' to start over." >&2
            exit 2
        fi
        codex exec \
            "${EXEC_FLAGS[@]}" \
            -o "$LAST_FILE" \
            -- "$PROMPT" \
            </dev/null \
            >"$EVENTS_FILE" \
            2>"$EVENTS_FILE.stderr" || {
                rc=$?
                echo "error: codex exec failed (rc=$rc); see $EVENTS_FILE.stderr" >&2
                tail -20 "$EVENTS_FILE.stderr" >&2
                exit 1
            }
        THREAD_ID="$(jq -r 'select(.type=="thread.started") | .thread_id' "$EVENTS_FILE" 2>/dev/null | head -1 || true)"
        [ -n "$THREAD_ID" ] && [ "$THREAD_ID" != "null" ] || {
            echo "error: no thread.started event found in $EVENTS_FILE" >&2
            exit 1
        }
        printf '%s\n' "$THREAD_ID" > "$THREAD_FILE"
        echo "started session for '$TARGET' (thread $THREAD_ID, sandbox=$SANDBOX)"
        echo "---"
        cat "$LAST_FILE"
        ;;

    resume)
        [ -n "$PROMPT" ] || { echo "error: a follow-up prompt is required for resume" >&2; exit 64; }
        [ -f "$THREAD_FILE" ] || {
            echo "error: no session found for '$TARGET' — use 'start' first" >&2
            exit 1
        }
        THREAD_ID="$(cat "$THREAD_FILE")"
        [ -n "$THREAD_ID" ] || { echo "error: $THREAD_FILE is empty — reset and start over" >&2; exit 1; }
        codex exec \
            "${EXEC_FLAGS[@]}" \
            -o "$LAST_FILE" \
            resume "$THREAD_ID" \
            -- "$PROMPT" \
            </dev/null \
            >>"$EVENTS_FILE" \
            2>>"$EVENTS_FILE.stderr" || {
                rc=$?
                echo "error: codex exec resume failed (rc=$rc); see $EVENTS_FILE.stderr" >&2
                tail -20 "$EVENTS_FILE.stderr" >&2
                exit 1
            }
        echo "resumed session for '$TARGET' (thread $THREAD_ID, sandbox=$SANDBOX)"
        echo "---"
        cat "$LAST_FILE"
        ;;

    show)
        [ -f "$LAST_FILE" ] || { echo "error: no output recorded for '$TARGET'" >&2; exit 1; }
        if [ -f "$THREAD_FILE" ]; then
            echo "session '$TARGET' (thread $(cat "$THREAD_FILE"))" >&2
            echo "---" >&2
        fi
        cat "$LAST_FILE"
        ;;

    reset)
        rm -f "$THREAD_FILE" "$LAST_FILE" "$EVENTS_FILE" "$EVENTS_FILE.stderr"
        echo "cleared session state for '$TARGET'"
        ;;

    *)
        usage
        ;;
esac
