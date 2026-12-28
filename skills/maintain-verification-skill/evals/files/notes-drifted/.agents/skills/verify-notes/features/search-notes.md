# Search notes

A user finds notes by a word in the title or the body.

## Sub-features

- S1: match on the title
- S2: match on the body
- S3: no match returns an empty list

## How to get to it (user POV)

- `GET /api/notes?q=<word>`

## Driving it with curl

Preconditions: a note titled `Eggs` with the body `a dozen`, created as in [Create a note](create-note.md) step 3.

1. `curl -s '<url>/api/notes?q=Eggs'` → lists `Eggs`.
2. `curl -s '<url>/api/notes?q=dozen'` → lists `Eggs`.
3. `curl -s '<url>/api/notes?q=zebra'` → `[]`.

## Gotchas

- The page has no search box.
