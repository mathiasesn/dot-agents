# ocr reviewer notes

The ocr reviewer's `<SKILL NOTES>` (SKILL.md, Step 2): fill in the flags for the target.

Pass the matching `ocr delegate preview` flags: `--from <base> --to <head>` for a range, `-c <sha>` for a commit, no flags for local changes. Always add `-B <file>` so it sees the intent, but `-B` aborts above 8,000 characters: write the context file's Intent section, cut to 7,500 characters, to `<scratchpad>/ocr-intent-<target-slug>.md` and pass that. Tell the reviewer to Read the full context file itself. For a file target, keep only the files in scope; when those files have no uncommitted changes, `ocr delegate preview` selects nothing, so the reviewer takes ocr's rules from `ocr delegate rule <paths>`, reviews the whole files itself and starts its reply with `NOTE: ocr has no whole-file mode; applied its rules directly`. Skip its fix step. Template rule 3 overrides the command's "only `+` lines" rule.
