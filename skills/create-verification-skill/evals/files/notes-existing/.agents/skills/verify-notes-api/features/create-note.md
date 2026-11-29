# Create a note

Creates a note through the JSON API and rejects a blank title.

## Sub-features
- `create-json` stores a title and body.
- `create-blank` rejects a blank title with 400.

## How to get to it (user POV)
- `POST /api/notes` with `{"title", "body"}`.

## Driving it with curl
Preconditions: launched per SKILL.md, empty database.
- **Create.** `curl -s -XPOST localhost:8765/api/notes -d '{"title":"Release checklist","body":"Tag"}'` returns 201 with an id.
- **Read back.** `curl -s 'localhost:8765/api/notes?q=Release'` lists `Release checklist`.
- **Blank.** `curl -s -o /dev/null -w '%{http_code}' -XPOST localhost:8765/api/notes -d '{"title":" "}'` prints `400`.

## Gotchas
- Titles are trimmed on save.
