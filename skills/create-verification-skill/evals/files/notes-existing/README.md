# notes-api

Run locally: `python3 app.py` (env: `PORT`, default 8000; `NOTES_DB`, default `notes.db`).

- `GET /` HTML page with a "New note" form and the "All notes" list
- `POST /api/notes` JSON `{"title", "body"}` creates a note
- `GET /api/notes?q=` search by title or body
- `GET /healthz` health and version
