---
name: verify-notes
description: Launch the notes app locally, drive its form and JSON API with curl, and keep responses as proof. Use to verify any notes change end to end.
---

# Verify notes

`ctl.sh` lives next to this file. Run it from anywhere; every command works in a fresh shell, given the run ID.

## Launch

```bash
.agents/skills/verify-notes/ctl.sh launch
```

Prints `RUN=<id>` and `URL=http://127.0.0.1:<port>`. The server runs in the background on a free port with its own empty database. The app contacts no outside service.

## Doctor

```bash
.agents/skills/verify-notes/ctl.sh doctor <run>
```

Exits non-zero with the reason if our process is gone or the app is not the expected version.

## Drive

Use `curl` with the printed URL and follow the [feature map](features/README.md). Data persists between commands of one run. After a failed step keep the evidence, run the independent steps, and repeat once from a fresh launch.

Verdict: `works`, `works, known defects` (only steps marked `Known defect:` fail) or `broken`.

## Evidence

Save each response to `~/.cache/verify-notes/<run>/evidence/<feature>-<step>.txt`. Cleanup keeps this folder. Capture the action, the state after it, and a read back through a second route.

## Cleanup

```bash
.agents/skills/verify-notes/ctl.sh cleanup <run>
```

Run it after the last step and after a failed run.
