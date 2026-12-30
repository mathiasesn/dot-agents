#!/usr/bin/env python3
"""Claude Code PreToolUse(Bash) hook: block `gh pr create` for a UI change that shows no screenshot.

The description needs an attached or linked image, or a line that says why there is none:
"Screenshots: n/a, <reason>" or "Screenshots: NOT DONE, <reason>".
It checks that an image is there, not that the image shows the change.
"""
import json
import os
import re
import subprocess
import sys

from git_identity_hook import PREFIXES

PREFIXES = PREFIXES | {"{", "export", "rtk", "proxy", "timeout"}
PLAIN = re.compile(r"[^\s\\'\"$`;&|()<>#]+")
HEREDOC = re.compile(r"<<-?[ \t]*(?:'([^'\n]+)'|\"([^\"\n]+)\"|\\?([\w.+-]+))")
VAR = re.compile(r"\$(?:\{(\w+)\}|(\w+))")
ASSIGN = re.compile(r"([A-Za-z_]\w*)=(.*)", re.DOTALL)
SHORT = {"B": "base", "F": "body-file", "H": "head", "R": "repo", "b": "body", "d": "draft", "e": "editor", "f": "fill",
         "h": "help", "w": "web"}
SWITCHES = {"draft", "dry-run", "editor", "fill", "fill-first", "fill-verbose", "help", "no-maintainer-edit", "web"}

UI_FILE = re.compile(r"\.(?:vue|svelte|astro|[jt]sx|css|scss|sass|less|styl|html?)$", re.IGNORECASE)
NOT_UI = re.compile(r"(?:^|/)(?:tests?|__tests__|specs?|e2e|evals?|fixtures?|__fixtures__|node_modules)/|\.(?:test|spec|stories)\.",
                    re.IGNORECASE)
IMAGE = re.compile(r"!\[[^\]\n]*\]\(<?https?://|<(?:img|video)\b[^>]*\bsrc=\\?[\"']?https?://"
                   r"|https://github\.com/user-attachments/assets/", re.IGNORECASE)
COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
# The reason has to be there, on the same line: the placeholder "<reason>" is not one.
NO_IMAGE = re.compile(r"\bscreenshots?\b[\s:*_`-]*(?:n/?a|not[ ]done)\b[ \t:;,.*_(`\"'–—-]*[^\W_]", re.IGNORECASE)

MESSAGE = """Blocked: this PR changes UI files ({files}), but its description shows no screenshot. Do one of these and run it again:
- Take a screenshot of each changed screen before and after the change, open it to check that it shows the change, and add
  --attach '<file>#<what it shows>' for each one (gh 2.99 or newer). Use seeded data or a test account, never customer data.
- Nothing a person can see changed: add the line "Screenshots: n/a, <reason>" to the description.
- The app can't run here, or gh is too old to upload: add the line "Screenshots: NOT DONE, <reason>".
Write what is true. Don't use n/a for a visible change."""


def git(cwd, *args):
    r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, check=False, timeout=10)
    return r.stdout.strip() if r.returncode == 0 else None


class Command:
    def __init__(self, source=None):
        self.words = []
        self.fed = []  # redirect targets and here-documents
        self.source = source  # the command that is piped into this one


def commands(s):
    """The commands in shell text, in order. "(" and ")" are where a subshell starts and ends."""
    # ponytail: enough shell to find a command and its words; eval, functions and script files are not followed.
    out, n = [], len(s)

    def expansion(i):
        """The text of the `...` or $... at i, and where it ends. Its commands go to out."""
        if s[i] == "`":
            j = re.compile(r"(?:[^`\\]|\\.)*", re.DOTALL).match(s, i + 1).end()
            inner = re.sub(r"\\([`\\$])", r"\1", s[i + 1:j])
            out.extend(["(", *commands(inner), ")"])
            return f"$({inner})", j + 1
        if s.startswith("$(", i):
            out.append("(")
            j = read(i + 2, ")") + 1
            out.append(")")
        elif s.startswith("${", i):
            j = s.find("}", i) + 1 or n
        else:
            j = i + 1
        return s[i:j], j

    def quoted(i):
        """The text of the double-quoted string that starts before i, and where it ends."""
        parts = []
        while i < n and s[i] != '"':
            if s[i] in "$`":
                part, i = expansion(i)
            elif s[i] == "\\":
                part, i = s[i:i + 2], i + 2
                part = "" if part == "\\\n" else part[1:] if part[1:] in ("$", "`", '"', "\\") else part
            else:
                j = re.compile(r"[^\"\\$`]+").match(s, i).end()
                part, i = s[i:j], j
            parts.append(part)
        return "".join(parts), i + 1

    def read(i, close=""):
        cmd, word, redirect, docs = Command(), None, False, []

        def end_word():
            nonlocal word, redirect
            if word is not None:
                (cmd.fed if redirect else cmd.words).append(word)
                word, redirect = None, False

        def end_command(piped=False):
            nonlocal cmd
            end_word()
            if cmd.words or cmd.fed:
                out.append(cmd)
            cmd = Command(cmd if piped else None)

        while i < n and s[i] != close:
            c = s[i]
            if m := PLAIN.match(s, i):
                word, i = (word or "") + m[0], m.end()
            elif c == "\\":
                if s[i + 1:i + 2] != "\n":
                    word = (word or "") + s[i + 1:i + 2]
                i += 2
            elif c == "'":
                j = s.find("'", i + 1)
                j = n if j < 0 else j
                word, i = (word or "") + s[i + 1:j], j + 1
            elif s.startswith("$'", i):
                j = re.compile(r"(?:[^'\\]|\\.)*", re.DOTALL).match(s, i + 2).end()
                word, i = (word or "") + re.sub(r"\\(.)", lambda m: "\n" if m[1] == "n" else m[1], s[i + 2:j]), j + 1
            elif c in "\"$`":
                part, i = quoted(i + 1) if c == '"' else expansion(i)
                word = (word or "") + part
            elif c == "#":
                if word is None:
                    j = s.find("\n", i)
                    i = n if j < 0 else j
                else:
                    word, i = word + c, i + 1
            elif c in "<>" or s.startswith("&>", i):
                end_word()
                if (m := HEREDOC.match(s, i)) and not s.startswith("<<<", i):
                    docs.append((cmd, m[1] or m[2] or m[3]))
                    i = m.end()
                elif s.startswith("(", i + 1):  # <(command)
                    i += 1
                else:
                    redirect, i = True, re.compile(r"&?[<>]+[&|]?").match(s, i).end()
            elif c in " \t\r":
                end_word()
                i += 1
            elif c == "\n":
                end_command()
                i += 1
                for owner, mark in docs:
                    m = re.compile(rf"^[ \t]*{re.escape(mark)}(?=[ \t]*(?:$|\)))", re.MULTILINE).search(s, i)
                    owner.fed.append(s[i:m.start()] if m else s[i:])
                    i = m.end() if m else n
                docs = []
            elif c == "(":
                end_command()
                out.append("(")
                i = read(i + 1, ")") + 1
                out.append(")")
            elif c in ";&|":
                m = re.compile(r"[;&|]+").match(s, i)
                end_command(piped=m[0] in ("|", "|&"))
                i = m.end()
            else:  # a ")" without "(", or other white space
                end_command()
                i += 1
        end_command()
        return i

    read(0)
    return out


def options(args):
    """The options of `gh pr create` by long name; the last value wins, as in gh."""
    found, args = {}, iter(args)
    for arg in args:
        name, given, value = arg[2:].partition("=")
        if not arg.startswith("--"):
            letters = arg[1:] if arg.startswith("-") else ""
            while SHORT.get(letters[:1]) in SWITCHES:
                found[SHORT[letters[0]]] = ""
                letters = letters[1:]
            if not letters:
                continue
            name, given, value = SHORT.get(letters[0], letters[0]), letters[1:], letters[1:].removeprefix("=")
        if not given and name not in SWITCHES:
            value = next(args, "")
        found[name] = value
    return found


def create_args(words):
    """The arguments when words are a `gh pr create` call, else None."""
    if not words or os.path.basename(words[0]) != "gh":
        return None
    before, names, i = [], [], 1
    while i < len(words) and len(names) < 2:
        size = 2 if words[i] in ("-R", "--repo") else 1
        (before if words[i].startswith("-") else names).extend(words[i:i + size])
        i += size
    return before + words[i:] if names in (["pr", "create"], ["pr", "new"]) else None


def ui_files(cwd, opts):
    """The UI files that the PR changes, or None when that can't be told."""
    repo, origin = opts.get("repo"), git(cwd, "remote", "get-url", "origin") or ""
    slug = "/".join(repo.split("/")[-2:]).lower() if repo else ""
    if slug and not re.search(rf"[:/]{re.escape(slug)}(?:\.git)?/?$", origin.lower()):
        return None
    head = opts.get("head", "").rpartition(":")[2]
    branch = head or git(cwd, "branch", "--show-current")
    base = opts.get("base") or git(cwd, "config", f"branch.{branch}.gh-merge-base")
    # ponytail: the base is looked up on origin only; read the remote from gh if forks need it.
    bases = [f"origin/{base}"] if base else ["origin/HEAD", "origin/main", "origin/master"]
    for left in bases:
        for right in ([head, f"origin/{head}"] if head else ["HEAD"]):
            names = git(cwd, "diff", "--name-only", "--no-renames", "-z", f"{left}...{right}", "--")
            if names is not None:
                return [n for n in names.split("\0") if UI_FILE.search(n) and not NOT_UI.search(n)]
    return None


def check_call(opts, cwd, call, earlier):
    """(kind, text) for one `gh pr create`: "block" or "warn" with a message, or None when it may run."""
    if opts.keys() & {"help", "dry-run", "web"} or opts.get("attach"):
        return None
    body, note = opts.get("body", ""), ""
    if path := opts.get("body-file"):
        feeds = [call.fed]
        if path == "-":
            while call := call.source:
                feeds.append(call.words + call.fed)
        else:  # a command before this one may write the file
            feeds += [texts for texts in earlier if path in texts]
        body = "\n".join(t for texts in feeds for t in texts).replace("\\n", "\n")
        try:
            with open(os.path.join(cwd, os.path.expanduser(path)), encoding="utf-8", errors="replace") as f:
                body += "\n" + f.read()
        except OSError:
            note = f"\nThe hook couldn't read the body file {path}: write it first and pass its literal path."
    elif re.search(r"\$[({A-Za-z_]", body) or any(o.startswith("fill") for o in opts):
        note = "\nThe hook couldn't read all of this description: write it to a file and pass --body-file <literal path>."
    body = COMMENT.sub("", body)
    if IMAGE.search(body) or NO_IMAGE.search(body):
        return None
    files = ui_files(cwd, opts)
    if files is None:
        return "warn", "Couldn't tell which files this PR changes, so its screenshots were not checked."
    if not files:
        return None
    shown = ", ".join(files[:3]) + (f" and {len(files) - 3} more" if len(files) > 3 else "")
    return "block", MESSAGE.format(files=shown) + note


def check(cmd, cwd):
    """The first "block" among the `gh pr create` calls in cmd, else a "warn", else None."""
    if not re.search(r"\bgh\b", cmd) or not re.search(r"\b(?:create|new)\b", cmd):
        return None
    env, dirs, earlier, warning = dict(os.environ), [], [], None

    def expand(text):
        return VAR.sub(lambda m: env.get(m[1] or m[2], m[0]), text)

    todo = commands(cmd)[::-1]
    while todo:
        call = todo.pop()
        if call == "(":
            dirs.append(cwd)
            continue
        if call == ")":
            cwd = dirs.pop()
            continue
        words, i, prefixed = call.words, 0, False
        while i < len(words):
            if m := ASSIGN.fullmatch(words[i]):
                env[m[1]] = expand(m[2])[:65536]
            elif words[i] in PREFIXES:
                prefixed = True
            elif not (prefixed and re.fullmatch(r"-.*|[\d.]+[smhd]?", words[i])):  # timeout -k 5 60
                break
            i += 1
        call.words, call.fed = [expand(w) for w in words[i:]], [expand(t) for t in call.fed]
        words = call.words
        if words[:1] in (["cd"], ["pushd"]):
            cwd = os.path.join(cwd, os.path.expanduser(next((w for w in words[1:] if not w.startswith("-")), "~")))
        elif words[:1] in (["bash"], ["sh"], ["zsh"]) and (at := next((k for k, w in enumerate(words) if re.fullmatch(r"-\w*c", w)), 0)):
            todo += [")", *reversed(commands(" ".join(words[at + 1:at + 2]))), "("]
        elif (args := create_args(words)) is not None:
            result = check_call(options(args), cwd, call, earlier)
            if result and result[0] == "block":
                return result
            warning = warning or result
        earlier.append(call.words + call.fed)
    return warning


def main():
    try:
        data = json.loads(sys.stdin.read() or "{}")
        cmd = data["tool_input"]["command"]
        result = check(cmd, data.get("cwd") or ".") if isinstance(cmd, str) else None
    except (ValueError, KeyError, TypeError, AttributeError, OSError, RecursionError, subprocess.SubprocessError):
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
