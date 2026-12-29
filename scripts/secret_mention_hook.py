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
    \.env(?:rc)?(?:[._-][\w.-]+)? | \.(?:bash|zsh)rc | \.(?:bash_)?profile | \.zprofile | \.zshenv
  | \.zlog(?:in|out) | \.bash_log(?:in|out)
  | \.bash_(?:aliases|history) | \.netrc | \.git-credentials | \.pgpass | \.npmrc | \.pypirc
  | \.vault-token | \.dev\.vars | \.claude\.json | credentials(?:\.json)? | id_[\w-]+
  | (?:id|deploy|git(?:hub|lab))[\w.-]*[_-](?:rsa|dsa|ecdsa|ed25519) | ssh_host_\w+_key | deploy[_-]key
  | [^/]*\.(?:pem|key|p12|pfx|tfvars) | secrets?\.(?:ya?ml|json) | [^/]*service[-_]account[^/]*\.json
  | \.ssh/(?!config\.d/)(?:.+/)?(?!(?:known_hosts|config|authorized_keys)$)[^/]+
  | \.aws/config | \.docker/config\.json | \.kube/config(?![_-]?maps?(?:[\d._-]|$))\d*(?:[._-][\w.-]+)? | gh/hosts\.ya?ml
  | application_default_credentials\.json | \.config/gcloud/(?:[^/]*\.db|legacy_credentials/.+)
  | \.azure/(?:msal_token_cache|service_principal_entries|accessTokens)[^/]*
) $""")
HARMLESS = re.compile(r"(?i)(?:\.pub|[._-](?:example|sample|template|dist))$")
BACKUP = re.compile(r"(?i)(?:~|\.(?:(?:old|bak|backup|orig|save)\d*|\d+))$")
KUBE_DIR = os.path.expanduser("~/.kube")
# A key has a long base64 line soon after its header and before the next "-----" or header; an example like "..." doesn't.
# What is between them is not checked, so a key in JSON, YAML or quotes counts too.
PRIVATE_KEY = re.compile(rb"(?s)(?:PuTTY-User-Key-File-\d+: |-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----)"
                         rb"(?:(?!-----|PuTTY-User).){0,2000}?[A-Za-z0-9+/]{60}")


def is_secret(path):
    """Judge by name, and by a private key in its first MiB: keys can have any name."""
    try:
        if os.path.isfile(path):
            with open(path, "rb") as f:
                if PRIVATE_KEY.search(f.read(1 << 20)):
                    return True
    except OSError:
        pass
    path = BACKUP.sub("", path)
    named = SECRET.search(path) or os.path.dirname(path) in (KUBE_DIR, os.path.realpath(KUBE_DIR))
    return named and not HARMLESS.search(path)


data = json.loads(sys.stdin.read() or "{}")
prompt, cwd = str(data.get("prompt") or ""), data.get("cwd") or "."
for m in MENTION.finditer(prompt):
    raw = (m.group(1) or m.group(2).rstrip(".,;:!?)]}>\"'")).strip()
    path = os.path.expanduser(raw)
    # `@file#L1-20` attaches lines of the file; a `#` can also be part of its name
    full = [os.path.abspath(os.path.join(cwd, p)) for p in (path, path.partition("#")[0], path.rpartition("#")[0]) if p]
    if any(is_secret(p) or is_secret(os.path.realpath(p)) for p in full):
        print(f"Blocked: @{raw} would paste the whole file, secrets included, into the "
              "conversation. Name the file without @ and say which part to look at; "
              "Claude can then read just that part.", file=sys.stderr)
        sys.exit(2)
