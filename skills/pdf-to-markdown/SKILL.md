---
name: pdf-to-markdown
description: >-
  Convert PDF files to clean Markdown using Microsoft's MarkItDown. Use this
  skill whenever the user wants to turn a PDF into Markdown, extract the text of
  a PDF as Markdown, "convert this PDF", "get the markdown from this paper/report",
  prepare a PDF for an LLM/RAG pipeline, or import a PDF into notes (Obsidian,
  Notion, etc.). Trigger it even when the user just hands over a .pdf and asks for
  its contents in Markdown, and even if they don't say the word "MarkItDown".
allowed-tools: Bash(markitdown *), Bash(uvx *), Bash(which *), Bash(pip install *), Bash(python3 -m pip install *), Bash(python3 -m markitdown *)
---

# PDF to Markdown

Convert one or more PDF files to Markdown using the `markitdown` CLI
(Microsoft MarkItDown). The CLI extracts the document's text layer and emits
Markdown — it does NOT run OCR on scanned/image-only PDFs (see Limitations).

## Workflow

### 1. Make sure markitdown is installed

Check first, in this order:

1. `which markitdown` — if found, use `markitdown` as below.
2. `which uvx` — if found, install nothing: replace `markitdown` in every
   command below with `uvx --from 'markitdown[pdf]' markitdown`. This keeps the
   system Python untouched.
3. Otherwise (e.g. a claude.ai sandbox without uv): ask the user before falling back to pip; on a yes, `pip install 'markitdown[pdf]'`.

The `[pdf]` extra is required — plain `markitdown` will fail on PDF input. If
the user approved the pip fallback and the sandbox has an externally-managed
Python and the install is rejected, retry with (never on the user's own
machine — use step 2 there):

```bash
pip install 'markitdown[pdf]' --break-system-packages
```

If `pip` is not on PATH, use `python3 -m pip` instead.

### 2. Convert

Single file, write to a named output:

```bash
markitdown input.pdf -o output.md
```

Or stream to stdout (useful when you want to read/inspect the result inline
rather than save it):

```bash
markitdown input.pdf
```

For multiple PDFs, loop over them and name each output after its source:

```bash
for f in *.pdf; do
  markitdown "$f" -o "${f%.pdf}.md"
done
```

### 3. Deliver the result

- If running where the user downloads files (e.g. Claude chat / Cowork), save
  the `.md` into the outputs directory and present it to the user.
- In Claude Code, write the `.md` next to the source PDF unless the user asked
  for a specific path.
- If the user only wants to see the content, convert to stdout and show a short
  preview rather than pasting the entire document back.

## Quality checks

After converting, glance at the output and flag problems rather than silently
returning garbage:

- **Empty or near-empty output** from a PDF that visibly has text almost always
  means a scanned/image-only PDF with no text layer. Tell the user OCR is
  needed (see Limitations) instead of returning the blank file.
- **Tables** may come through as loose text. Note this if the source clearly
  had tables and the user cares about them.
- Preserve the output verbatim; do not "clean up" or rewrite the extracted
  content unless the user asks.

## Limitations

- **No OCR.** MarkItDown reads the embedded text layer. Scanned PDFs (pictures
  of pages) produce little or no text. For those, the user needs an OCR-capable
  tool — `marker-pdf`, `docling`, or running OCR (e.g. `ocrmypdf`) on the PDF
  first, then converting. Surface this; don't pretend the conversion worked.
- **Complex layouts** (multi-column papers, heavy tables, equations) convert
  with lower fidelity than dedicated layout-aware tools like `marker-pdf`. For
  high-fidelity academic/technical PDFs, mention that alternative.
- MarkItDown also handles many non-PDF formats (Office docs, HTML, images,
  audio), but each needs its own extra: use `markitdown[all]` instead of
  `markitdown[pdf]` (in the install or the `uvx --from`) for those.
