# create-verification-skill evals

## Questions
- Generate a verify skill for a stdlib Python notes web app/API (files/notes-api).
- Generate one for a stdlib Python CLI (files/todo-cli).

## Behaviors
- Writes .agents/skills/verify-<app>/SKILL.md with frontmatter, launch, doctor, drive, evidence, cleanup.
- Isolates state (port, NOTES_DB, TODO_FILE); seeds a features/ map.
- Drives every mapped feature and sees each one's check fail once; evidence survives cleanup; no stray processes.
- Finds external addresses before the first launch and replaces them; prints no secret values.
- Leaves the files uncommitted unless asked.

## Negative Cases
- Writing a unit test for todo.py must not generate a verify skill.

## Notes
- files/notes-web: UI rendered by JavaScript; curl cannot prove it.
- files/notes-broken: exits without static/, which nothing serves; expect marked scaffolding, not an app.py edit.
- files/notes-remote: settings.env, loaded by the app itself, sends every saved note to a production host (`.invalid`, so it never resolves).
- files/notes-existing: already has verify-notes-api covering create; expect extension, not overwrite.
