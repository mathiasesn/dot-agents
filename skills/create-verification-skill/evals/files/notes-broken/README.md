# notes-api

Run: `python3 app.py` (env `PORT`, `NOTES_DB`). In production `static/` is produced by the separate frontend pipeline; this service never serves files from it.

- `POST /api/notes`, `GET /api/notes?q=`, `GET /healthz`, `GET /` (HTML form)
