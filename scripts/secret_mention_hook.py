#!/usr/bin/env python3
"""Claude Code UserPromptSubmit hook: block a prompt that @-attaches a secrets file.

An @-mention inlines the whole file into the transcript, and permission deny rules
don't stop it, so a `@~/.bashrc` sends every exported API key along.
"""
import json
import re
import sys

SECRET = re.compile(
    r"(?:^|\s)@\S*?(?:\.(?:bash|zsh)rc|\.(?:bash_)?profile|\.env(?:\.[\w-]+)?|\.netrc"
    r"|\.git-credentials|\.pgpass|credentials(?:\.json)?|\.ssh/id_[\w-]+)(?=$|[\s,;:)]|\.(?:\s|$))"
)

m = SECRET.search(json.load(sys.stdin).get("prompt", ""))
if m:
    print(f"Blocked: {m.group().strip()} would paste the whole file, secrets included, into "
             "the conversation. Name the file without @ and say which part to look at; "
             "Claude can then read just that part.", file=sys.stderr)
    sys.exit(2)
