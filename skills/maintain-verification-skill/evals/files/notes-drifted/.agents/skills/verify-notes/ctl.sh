#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)
base="$HOME/.cache/verify-notes"
cmd=${1:?launch, doctor or cleanup}

if [[ $cmd == launch ]]; then
  run=$(date +%s)-$$
  port=$(python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
  mkdir -p "$base/$run/state" "$base/$run/evidence"
  cd "$root"
  PORT=$port NOTES_DB="$base/$run/state/notes.db" nohup python3 "$root/app.py" >"$base/$run/state/app.log" 2>&1 </dev/null &
  echo $! >"$base/$run/state/pid"
  echo "$port" >"$base/$run/state/port"
  ready=
  for _ in $(seq 50); do
    curl -fsS "http://127.0.0.1:$port/healthz" >/dev/null 2>&1 && { ready=1; break; }
    sleep 0.1
  done
  echo "RUN=$run"
  echo "URL=http://127.0.0.1:$port"
  [[ $ready ]] || { echo "app did not become ready, see $base/$run/state/app.log" >&2; exit 1; }
  exit
fi

run=${2:?run id}
[[ $run =~ ^[0-9]+-[0-9]+$ ]] || { echo "bad run id" >&2; exit 2; }
state="$base/$run/state"
pid=$(cat "$state/pid" 2>/dev/null) || { echo "no such run: $run" >&2; exit 1; }
ours() { ps -p "$pid" -o args= 2>/dev/null | grep -qF "$root/app.py"; }

case $cmd in
doctor)
  ours || { echo "app process $pid is gone" >&2; exit 1; }
  curl -fsS "http://127.0.0.1:$(cat "$state/port")/healthz" | grep -q '"version": "1.2.0"' || { echo "unexpected version" >&2; exit 1; }
  echo ok
  ;;
cleanup)
  if ours; then kill "$pid"; fi
  rm -f "$state/pid" "$state/port" "$state/notes.db" "$state/app.log"
  rmdir "$state"
  ;;
*) echo "unknown command: $cmd" >&2; exit 2 ;;
esac
