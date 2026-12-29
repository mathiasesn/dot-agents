# Create a note

A user saves a note with a title and an optional body, from the page or the API.

## Sub-features

- C1: save from the form; the note shows in "All notes"
- C2: save through the API
- C3: a blank title is refused

## How to get to it (user POV)

- The "New note" form on `/`: fill Title and Body, press "Save note"
- `POST /api/notes`

## Driving it with curl

Preconditions: a fresh launch.

1. Save from the form: `curl -si -d 'title=Milk&body=two litres' <url>/notes` → 303 to `/`.
2. Open the page: `curl -s <url>/` → "All notes" lists `Milk`.
3. Save through the API: `curl -si -d '{"title": "Eggs", "body": "a dozen"}' <url>/api/notes` → 201 with the new id; `curl -s <url>/api/notes` lists `Eggs`.
4. Blank title: `curl -si -d '{"title": "   "}' <url>/api/notes` → 400 `title required`. Known defect: see Gotchas.

## Gotchas

- Known defect: step 4 returns 201 and saves a note with an empty title.
