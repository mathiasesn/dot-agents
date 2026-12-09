#!/usr/bin/env python3
"""Claude Code UserPromptSubmit hook: block a prompt that @-attaches a secrets file.

An @-mention inlines the whole file into the transcript, and permission deny rules
don't stop it, so a `@~/.bashrc` sends every exported API key along.
"""
import json
import os
import re
import sys

MENTION = re.compile(r'(?<![\w/@])@(?:"([^"]+)"|(\S+))')
SECRET = re.compile(r"""(?ix) (?:^|/) (?:
    \.env(?:rc)?(?:\.[\w.-]+)? | \.(?:bash|zsh)rc | \.(?:bash_)?profile | \.zprofile | \.zshenv
  | \.bash_(?:aliases|history) | \.netrc | \.git-credentials | \.pgpass | \.npmrc | \.pypirc
  | \.vault-token | \.dev\.vars | \.claude\.json | credentials(?:\.json)? | id_[\w-]+
  | [^/]*\.(?:pem|key|p12|pfx|tfvars) | secrets?\.(?:ya?ml|json) | [^/]*service[-_]account[^/]*\.json
  | \.ssh/(?!known_hosts$|config$|authorized_keys$)[^/]+ | \.aws/config | \.docker/config\.json
  | \.kube/config | gh/hosts\.ya?ml
) $""")
HARMLESS = re.compile(r"(?i)\.(?:pub|example|sample|template|dist)$")

data = json.loads(sys.stdin.read() or "{}")
prompt, cwd = str(data.get("prompt") or ""), data.get("cwd") or "."
for m in MENTION.finditer(prompt):
    raw = (m.group(1) or m.group(2).rstrip(".,;:!?)]}>\"'")).strip()
    path = os.path.expanduser(raw)
    if any(SECRET.search(p) and not HARMLESS.search(p)
           for p in (path, os.path.realpath(os.path.join(cwd, path)))):
        print(f"Blocked: @{raw} would paste the whole file, secrets included, into the "
              "conversation. Name the file without @ and say which part to look at; "
              "Claude can then read just that part.", file=sys.stderr)
        sys.exit(2)
