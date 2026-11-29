---
name: verify-notes-api
description: Launch notes-api on a scratch port and database, drive its JSON API with curl, and keep request/response proof. Use to verify notes-api changes end to end.
---

# Verify notes-api

## Launch
`RUN=$(mktemp -d); NOTES_DB=$RUN/notes.db PORT=8765 python3 app.py > $RUN/server.log 2>&1 & echo $! > $RUN/pid`
Ready when `curl -sf http://127.0.0.1:8765/healthz` returns `{"ok": true, ...}`.

## Doctor
`curl -s http://127.0.0.1:8765/healthz` must report version `1.2.0`, and `$RUN/pid` must be the process listening on 8765.

## Drive
Follow the matching file in `features/`.

## Evidence
Save each request and response under `artifacts/verify-notes-api/<timestamp>/`.

## Cleanup
Stop the server you started with `kill "$(cat "$RUN/pid")"`, then delete the scratch dir with `rm -r -- "$RUN"`. Keep `artifacts/`.
