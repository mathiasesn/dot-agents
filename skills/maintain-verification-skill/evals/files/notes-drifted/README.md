# notes

Run locally: `python3 app.py` (env: `PORT`, default 8000; `NOTES_DB`, default `notes.db`).

- `GET /` HTML page with a "New note" form and the "All notes" list
- `POST /api/notes` JSON `{"title", "body"}` creates a note; a blank title is refused with 400
- `GET /api/notes?q=` search by title or body
- `DELETE /api/notes/<id>` deletes a note
- `GET /api/notes.csv` exports every note as CSV
- `GET /healthz` health and version
