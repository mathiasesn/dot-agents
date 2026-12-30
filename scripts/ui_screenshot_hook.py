#!/usr/bin/env python3
"""Claude Code PreToolUse(Bash) hook: block `gh pr create` for a UI change that shows no screenshot.

The description needs an attached or linked image, or a line that says why there is none:
"Screenshots: n/a, <reason>" or "Screenshots: NOT DONE, <reason>".
It checks that an image is there, not that the image shows the change.
"""
import json
import os
import re
import shlex
import subprocess
import sys

# ponytail: a quoted text with a line that starts with "gh pr create" counts as a call too.
CREATE = re.compile(r"(?:^|[\n;&|(`])[ \t]*(?:(?:\w+=(?:\"[^\"]*\"|'[^']*'|[^\s;&|]*)|rtk|proxy|command|env|time|then|do|!)[ \t]+)*"
                    r"(?:[\w./~-]*/)?gh[ \t]+pr[ \t]+(?:create|new)(?![\w-])")
HEREDOC = re.compile(r"(<<-?[ \t]*(['\"]?)(\w+)\2[^\n]*\n)(?:.*?\n)??[ \t]*\3(?=[\s)]|$)", re.DOTALL)
CD = re.compile(r"(?:^|[\n;&|(])[ \t]*cd[ \t]+(\"[^\"]*\"|'[^']*'|[^\s;&|]+)")
ASSIGN = re.compile(r"(?:^|[\s;&|(])([A-Za-z_]\w*)=(\"[^\"]*\"|'[^']*'|[^\s;&|]*)")
VAR = re.compile(r"\$(?:\{(\w+)\}|(\w+))")
PUNCTUATION = ";&|()<>\n"

UI_FILE = re.compile(r"\.(?:vue|svelte|astro|[jt]sx|css|scss|sass|less|styl|html?)$", re.IGNORECASE)
NOT_UI = re.compile(r"(?:^|/)(?:tests?|__tests__|specs?|e2e|evals?|fixtures?|__fixtures__|node_modules)/|\.(?:test|spec|stories)\.",
                    re.IGNORECASE)
IMAGE = re.compile(r"!\[[^\]\n]*\]\(<?https?://|<(?:img|video)\b[^>]*\bsrc=\\?[\"']?https?://"
                   r"|https://github\.com/user-attachments/assets/", re.IGNORECASE)
COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
# The reason has to be there: the placeholder "<reason>" is not one.
NO_IMAGE = re.compile(r"\bscreenshots?\b[\s:*_]*(?:n/?a|not[ ]done)\b[\s:;,.*_(–-]*[^\W_]", re.IGNORECASE)

MESSAGE = """Blocked: this PR changes UI files ({files}), but its description shows no screenshot. Do one of these and run it again:
- Take a screenshot of each changed screen before and after the change, open it to check that it shows the change, and add
  --attach '<file>#<what it shows>' for each one. Use seeded data or a test account, never customer data.
- Nothing a person can see changed: add the line "Screenshots: n/a, <reason>" to the description.
- The app can't run here: add the line "Screenshots: NOT DONE, <reason>".
Write what is true. Don't use n/a for a visible change."""


def git(cwd, *args):
    r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, check=False, timeout=10)
    return r.stdout.strip() if r.returncode == 0 else None


def arguments(text):
    """The words of the call that text starts in, up to the end of that command."""
    lex = shlex.shlex(text, posix=True, punctuation_chars=PUNCTUATION)
    lex.whitespace, lex.whitespace_split, lex.commenters = " \t\r", True, ""
    args = []
    try:
        for word in lex:
            if word and set(word) <= set(PUNCTUATION):
                break
            args.append(word)
    except ValueError:  # an unclosed quote: keep what was read
        pass
    return args


def option(args, short, long):
    for i, arg in enumerate(args):
        if arg in (short, long):
            return args[i + 1] if i + 1 < len(args) else None
        if arg.startswith(long + "="):
            return arg[len(long) + 1:]
        if arg.startswith(short) and not arg.startswith("--"):
            return arg[len(short):].removeprefix("=")
    return None


def ui_files(cwd, args):
    """The UI files that the PR changes, or None when that can't be told."""
    repo, origin = option(args, "-R", "--repo"), git(cwd, "remote", "get-url", "origin") or ""
    slug = "/".join(repo.split("/")[-2:]).lower() if repo else ""
    if slug and not re.search(rf"[:/]{re.escape(slug)}(?:\.git)?/?$", origin.lower()):
        return None
    head = (option(args, "-H", "--head") or "").rpartition(":")[2]
    branch = head or git(cwd, "branch", "--show-current")
    base = option(args, "-B", "--base") or git(cwd, "config", f"branch.{branch}.gh-merge-base")
    # ponytail: the base is looked up on origin only; read the remote from gh if forks need it.
    bases = [f"origin/{base}"] if base else ["origin/HEAD", "origin/main", "origin/master"]
    for left in bases:
        for right in ([head, f"origin/{head}"] if head else ["HEAD"]):
            names = git(cwd, "diff", "--name-only", "--no-renames", "-z", f"{left}...{right}", "--")
            if names is not None:
                return [n for n in names.split("\0") if UI_FILE.search(n) and not NOT_UI.search(n)]
    return None


def check(cmd, cwd):
    """(kind, text): "block" or "warn" with a message, or None when the command may run."""
    cmd = cmd.replace("\\\n", " ")
    plain = HEREDOC.sub(r"\1", cmd)  # text in a here-document is not a command
    call = CREATE.search(plain)
    if not call:
        return None
    args = arguments(plain[call.end():])
    if {"--help", "--dry-run"} & set(args):
        return None
    env = dict(os.environ)

    def expand(text):
        return VAR.sub(lambda m: env.get(m[1] or m[2], m[0]), text)

    for m in ASSIGN.finditer(plain[:call.end()]):
        env[m[1]] = expand(m[2].strip("\"'"))[:4096]
    args = [expand(a) for a in args]
    for m in CD.finditer(plain[:call.start() + 1]):
        cwd = os.path.join(cwd, os.path.expanduser(expand(m[1].strip("\"'"))))

    if any(a == "--attach" or a.startswith("--attach=") for a in args):
        return None
    text, note = cmd, ""
    if path := option(args, "-F", "--body-file"):
        try:
            with open(os.path.join(cwd, os.path.expanduser(path)), encoding="utf-8", errors="replace") as f:
                text += "\n" + f.read()
        except OSError:
            note = f"\nThe hook couldn't read the body file {path}: write it first and pass its literal path."
    text = COMMENT.sub("", text)
    if IMAGE.search(text) or NO_IMAGE.search(text):
        return None
    files = ui_files(cwd, args)
    if files is None:
        return "warn", "Couldn't tell which files this PR changes, so its screenshots were not checked."
    if not files:
        return None
    shown = ", ".join(files[:3]) + (f" and {len(files) - 3} more" if len(files) > 3 else "")
    return "block", MESSAGE.format(files=shown) + note


def main():
    try:
        data = json.loads(sys.stdin.read() or "{}")
        cmd = data["tool_input"]["command"]
        result = check(cmd, data.get("cwd") or ".") if isinstance(cmd, str) else None
    except (ValueError, KeyError, TypeError, AttributeError, OSError, subprocess.SubprocessError):
        return 0
    if not result:
        return 0
    kind, message = result
    if kind == "warn":
        print(json.dumps({"systemMessage": message}))
        return 0
    print(message, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
