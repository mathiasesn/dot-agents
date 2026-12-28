#!/usr/bin/env python3
"""Claude Code PreToolUse(Bash) hook: always ask before `round.py post --submit`.

Even if `python3` or `round.py` is allowlisted, publishing a review and updating a PR
description require an interactive confirmation showing the drafted summary and description.

Whether to ask is decided on the raw text, so wrappers, line breaks and quoting cannot hide a call; mentioning the
command (echo, rg, a commit message) asks too. Parsing only builds the preview.
"""
import json
import os
import re
import shlex
import sys

# ponytail: matches spelled-out text; a call assembled at runtime (base64, a script file) is not caught.
GATED = re.compile(r"(?=.*\bround\b)(?=.*--submit\b)"
                   r"|(?=.*(?:\bround\.[a-z]|(?:from|import).*\bround\b(?!\s*\()))(?=.*(?:submit\s*=|submit_review))", re.DOTALL)
ASSIGN = re.compile(r"([A-Za-z_]\w*)=(.*)", re.DOTALL)
VAR = re.compile(r"\$(?:\{(\w+)\}|(\w+))")
PUNCTUATION = ";&|()<>\n"
PREVIEW_LIMIT = 600
UNKNOWN = "The draft could not be previewed: inspect the command before allowing."


def words(cmd):
    lex = shlex.shlex(cmd, posix=True, punctuation_chars=PUNCTUATION)
    lex.whitespace, lex.whitespace_split, lex.commenters = " \t\r", True, ""
    for word in lex:
        if "round.py" in word and " post " in word:  # bash -c '...' or "$(...)"
            yield from words(word)
        else:
            yield word


def submit_calls(cmd, cwd):
    """[(state path, draft path)] of the `round.py post --submit` calls that can be read from the text."""
    env, calls, toks = {}, [], list(words(cmd))

    def expand(text):
        return VAR.sub(lambda m: {**os.environ, **env}.get(m[1] or m[2], m[0]), text)

    for i, tok in enumerate(toks):
        if m := ASSIGN.fullmatch(tok):
            env[m[1]] = expand(m[2])
        elif tok == "cd" and i + 1 < len(toks):
            cwd = os.path.join(cwd, os.path.expanduser(expand(toks[i + 1])))
        elif tok == "post" and i and os.path.basename(expand(toks[i - 1])) == "round.py":
            end = next((j for j in range(i, len(toks)) if set(toks[j]) <= set(PUNCTUATION)), len(toks))
            args = []
            for raw in toks[i + 1:end]:
                arg = expand(raw)  # one variable can hold several arguments, or one path with spaces
                args += arg.split() if raw.startswith("$") and not os.path.exists(os.path.join(cwd, arg)) else [arg]
            paths = args[args.index("--") + 1:] if "--" in args else [a for a in args if a != "--submit"]
            if "--submit" in args and len(paths) >= 2:
                calls.append(tuple(os.path.join(cwd, os.path.expanduser(p)) for p in paths[:2]))
    return calls


def clip(text):
    return text if len(text) <= PREVIEW_LIMIT else text[:PREVIEW_LIMIT] + "... [truncated]"


def preview(state_path, draft_path):
    sys.dont_write_bytecode = True
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "../skills/address-review/scripts"))
    import round as rnd  # the parser that post itself uses, so the preview is what gets published
    with open(state_path, encoding="utf-8") as f:
        state = json.load(f)
    with open(draft_path, encoding="utf-8", newline="") as f:
        replies, rest = rnd.parse_draft(f.read().replace("\r\n", "\n"))
    parts = [f"{state['repo']}#{state['n']}: {len(replies)} {'reply' if len(replies) == 1 else 'replies'}"
             + (", updates PR description" if "description" in rest else "") + f" ({draft_path})",
             "Summary:\n" + clip(rest["summary"])]
    if "description" in rest:
        parts.append("Description:\n" + clip(rest["description"]))
    return "\n\n".join(parts)


def main():
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return
    if not isinstance(data, dict):
        return
    cmd = str((data.get("tool_input") or {}).get("command") or "").replace("\\\n", "")
    text = re.sub(r"""["'\\]""", "", cmd)  # --sub"mit" is still --submit
    if "round" not in text or "submit" not in text or not GATED.match(text):  # GATED alone is quadratic in imports
        return
    parts = []
    try:
        for paths in submit_calls(cmd, data.get("cwd") or "."):
            parts.append(preview(*paths))
    except (Exception, SystemExit):  # parse_draft exits on an invalid draft; a failed preview must still ask
        parts.append(UNKNOWN)
    if not parts or cmd.count("--submit") > len(parts):
        parts.append(UNKNOWN)
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "ask",
        "permissionDecisionReason": "Confirm publishing via round.py post --submit.\n\n" + "\n\n---\n\n".join(parts)}}))


if __name__ == "__main__":
    main()
