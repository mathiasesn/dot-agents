# Delete a note

A user removes a note for good.

## Sub-features

- D1: delete an existing note
- D2: deleting a missing note says so

## How to get to it (user POV)

- `DELETE /api/notes/<id>`

## Driving it with curl

Preconditions: a note, created as in [Create a note](create-note.md) step 3; use the id it returned.

1. `curl -si -X DELETE <url>/api/notes/<id>` → 200 `{"deleted": 1}`.
2. `curl -si -X DELETE <url>/api/notes/99999` → 404 `{"deleted": 0}`.

## Gotchas

- The page has no delete button.
