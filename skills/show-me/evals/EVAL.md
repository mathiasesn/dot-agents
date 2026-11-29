# show-me evaluation guidance

Cases run headless against the fixture repo `/workspace/input/exporter`, a tiny
orders-to-CSV service: `cli.main` → `api.export_endpoint` → `db.fetch_rows` and
`export.rows_to_csv`. The prompt states where the answer is read, since the
sandbox has no real terminal or GitHub.

## Questions

- "/show-me how an export request flows through the code. I read your reply in the
  Claude Code terminal."
- "Use show-me to add a diagram of the export flow to PR_BODY.md (the GitHub PR description)."
- "/show-me what the file tree looks like after splitting export.py, in the terminal."

## Behaviors

- Terminal: the diagram is in a ```text block made of ASCII and box-drawing characters,
  lines within 80 columns, and there is no ```mermaid block.
- GitHub or Markdown file: the diagram is a ```mermaid block (`flowchart`,
  `sequenceDiagram` or `stateDiagram-v2`) written into that file.
- Uses real names from the code (`export_endpoint`, `fetch_rows`, `rows_to_csv`, `main`).
- A structural change is shown as a `diff`.
- Short prose; never changes source files or tests.

## Negative Cases

- A one-sentence factual question about `rows_to_csv`: answer in prose, no diagram.
- Fixing a README typo: just fix it.
