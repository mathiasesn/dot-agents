#!/usr/bin/env python3
"""Claude Code PreToolUse(Bash) hook: always ask before `round.py post --submit`.

Even if `python3` or `round.py` is allowlisted, publishing a review and updating a PR
description require an interactive confirmation showing the drafted summary and description.
"""
import json
import os
import re
import shlex
import sys

SEPARATORS = {";", "&", "&&", "|", "||", "|&", ";;", "\n", "(", ")", "{", "}"}
PREFIXES = {"if", "then", "else", "elif", "do", "while", "until", "!", "time", "command",
            "exec", "nohup", "sudo", "xargs", "env"}
PY_VALUE_OPTS = {"-W", "-X", "--check-hash-based-pycs"}
UV_VALUE_OPTS = {"--python", "-p", "--directory", "--project", "--with", "--with-editable",
                 "--with-requirements", "--env-file", "--group", "--extra", "--index", "--default-index"}
VAR = re.compile(r"\$(?:\{(\w+)\}|(\w+))")
ASSIGN = re.compile(r"([A-Za-z_]\w*)=(.*)", re.DOTALL)
PY_BIN = re.compile(r"^python(?:\d+(?:\.\d+)*)?$")
FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
PREVIEW_LIMIT = 600


def ask(reason):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "ask",
        "permissionDecisionReason": reason}}))


def tokens(cmd):
    lex = shlex.shlex(cmd, posix=True, punctuation_chars="();<>|&\n")
    lex.whitespace, lex.whitespace_split, lex.commenters = " \t\r", True, ""
    return list(lex)


def expand(val, env):
    merged = {**os.environ, **env}
    return VAR.sub(lambda m: merged.get(m.group(1) or m.group(2), m.group(0)), val)


def join(base, path, env=None):
    return os.path.normpath(os.path.join(base, os.path.expanduser(expand(path, env or {}))))


def round_subargs(word, args, env):
    """Return ('round', subargs), ('inline', code), or None for one command segment."""
    base = os.path.basename(expand(word, env))
    if base == "round.py":
        return ("round", args)
    if base == "uv" and args[:1] == ["run"]:
        i = 1
        while i < len(args) and args[i].startswith("-"):
            a = args[i]
            if a == "--":
                i += 1
                break
            i += 2 if a in UV_VALUE_OPTS and i + 1 < len(args) else 1
        if i < len(args):
            return round_subargs(args[i], args[i + 1:], env)
        return None
    if not PY_BIN.match(base):
        return None
    i = 0
    while i < len(args) and args[i].startswith("-") and args[i] != "-":
        a = args[i]
        if a == "--":
            i += 1
            break
        if a == "-c":
            return ("inline", args[i + 1] if i + 1 < len(args) else "")
        if a.startswith("-c") and len(a) > 2:
            return ("inline", a[2:])
        if a == "-m":
            return None
        i += 2 if a in PY_VALUE_OPTS and i + 1 < len(args) else 1
    if i < len(args) and os.path.basename(expand(args[i], env)) == "round.py":
        return ("round", args[i + 1:])
    return None


def inspect_post(subargs, cwd, env):
    """Return a dict describing a gated `round.py post` call, or None if not `--submit`."""
    if not subargs:
        return None
    expanded = [expand(a, env) for a in subargs]
    if expanded[0] != "post":
        if any(a.endswith("$") or "$(" in a or "`" in a for a in expanded):
            return {"cwd": cwd, "env": dict(env), "json_path": None, "draft_path": None, "uncertain_args": True}
        return None
    submit, pos, opts_done, suspicious = False, [], False, False
    for a in expanded[1:]:
        if a.endswith("$") or "$(" in a or "`" in a:
            suspicious = True
        if not opts_done and a == "--":
            opts_done = True
        elif not opts_done and a == "--submit":
            submit = True
        elif not opts_done and a.startswith("-"):
            continue
        else:
            pos.append(a)
    if not submit and not (suspicious or (len(pos) > 3 and any("$" in a for a in expanded[1:]))):
        return None
    return {
        "cwd": cwd,
        "env": dict(env),
        "json_path": pos[0] if len(pos) > 0 else None,
        "draft_path": pos[1] if len(pos) > 1 else None,
        "uncertain_args": not submit,
    }


def scan(cmd, cwd, env, found):
    stack, cmd_start, i, toks = [], True, 0, tokens(cmd)
    while i < len(toks):
        t = toks[i]
        if t in SEPARATORS:
            if t == "(":
                stack.append((cwd, dict(env)))
            elif t == ")" and stack:
                cwd, env = stack.pop()
            cmd_start, i = True, i + 1
            continue
        if not cmd_start:
            i += 1
            continue
        cmd_start = False
        j, local_env = i, {}
        while j < len(toks) and toks[j] not in SEPARATORS:
            tok = toks[j]
            if tok in PREFIXES:
                j += 1
            elif tok == "timeout":
                j += 1
                while j < len(toks) and toks[j] not in SEPARATORS and toks[j].startswith("-"):
                    j += 2 if toks[j] in ("-s", "--signal", "-k", "--kill-after") and j + 1 < len(toks) else 1
                if j < len(toks) and toks[j] not in SEPARATORS:
                    j += 1
            elif (m := ASSIGN.fullmatch(tok)):
                local_env[m.group(1)] = expand(m.group(2), {**env, **local_env})
                j += 1
            else:
                break
        end, depth = j, 0
        while end < len(toks):
            tk = toks[end]
            if tk == "(" and end > j and toks[end - 1].endswith("$"):
                depth += 1
            elif depth and tk == "(":
                depth += 1
            elif depth and tk == ")":
                depth -= 1
            elif not depth and tk in SEPARATORS:
                break
            end += 1
        if j == end:
            env.update(local_env)
            i = end
            continue
        seg_env = {**env, **local_env}
        word, args = expand(toks[j], seg_env), toks[j + 1:end]
        args = args[:next((k for k, a in enumerate(args) if a.startswith("#")), len(args))]
        if word in ("cd", "pushd"):
            dest = next((a for a in args if a == "-" or not a.startswith("-")), "~")
            cwd = join(cwd, dest, seg_env)
        elif word in ("sh", "bash", "zsh") and "-c" in args[:-1]:
            scan(args[args.index("-c") + 1], cwd, dict(seg_env), found)
        else:
            hit = round_subargs(word, args, seg_env)
            if hit:
                kind, payload = hit
                if kind == "inline":
                    if re.search(r"\bround(?:\.py)?\b", payload) and re.search(r"--submit|submit\s*=\s*True|submit_review", payload):
                        found.append({"inline": True})
                elif (info := inspect_post(payload, cwd, seg_env)):
                    found.append(info)
        i = end


def parse_draft_preview(text):
    replies, sections, key, buf, fence = 0, {}, None, [], None
    for line in text.replace("\r\n", "\n").splitlines():
        m = FENCE.match(line)
        if fence:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not line[m.end():].strip():
                fence = None
        elif m:
            fence = m.group(1)
        elif line.startswith("=== "):
            if key:
                sections[key] = "\n".join(buf).strip()
            parts = line[4:].strip().split()
            if len(parts) == 2 and parts[0] == "reply":
                replies += 1
                key, buf = None, []
            elif len(parts) == 1 and parts[0] in ("summary", "description", "log"):
                key, buf = parts[0], []
            else:
                key, buf = None, []
            continue
        if key:
            buf.append(line)
    if key:
        sections[key] = "\n".join(buf).strip()
    return replies, sections.get("summary", ""), sections.get("description", "")


def clip(text):
    text = text.strip()
    return text if len(text) <= PREVIEW_LIMIT else text[:PREVIEW_LIMIT] + "... [truncated]"


def format_reason(item):
    if item.get("inline"):
        return "Confirm publishing: inline Python invokes round.py submission. Inspect the command before allowing."
    if item.get("uncertain_args"):
        return "Confirm publishing: round.py post uses dynamic shell arguments that may enable --submit. Inspect the command before allowing."
    cwd, env = item["cwd"], item["env"]
    target = "PR"
    if item.get("json_path"):
        try:
            st = json.loads(open(join(cwd, item["json_path"], env)).read())
            if isinstance(st, dict) and st.get("repo") and st.get("n"):
                target = f"{st['repo']}#{st['n']}"
        except (OSError, ValueError):
            pass
    draft_path = item.get("draft_path")
    if not draft_path:
        return f"Confirm publishing via round.py post --submit ({target}). Draft path missing; inspect the command before allowing."
    full_draft = join(cwd, draft_path, env)
    try:
        raw = open(full_draft).read()
    except OSError:
        return f"Confirm publishing via round.py post --submit ({target}). Draft file not readable yet ({draft_path}); inspect the command before allowing."
    replies, summary, description = parse_draft_preview(raw)
    parts = [f"Confirm publishing via round.py post --submit ({target}: {replies} {'reply' if replies == 1 else 'replies'}"
             + (", updates PR description" if description else "") + ")."]
    if summary:
        parts.append("Summary:\n" + clip(summary))
    if description:
        parts.append("Description:\n" + clip(description))
    return "\n\n".join(parts)


def main():
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return
    if not isinstance(data, dict):
        return
    cmd = str((data.get("tool_input") or {}).get("command") or "")
    if not cmd or "round" not in cmd:
        return
    cwd = data.get("cwd") or "."
    found = []
    try:
        scan(cmd, cwd, {}, found)
    except ValueError:
        if re.search(r"round\.py\b", cmd) and ("--submit" in cmd or re.search(r"\bpost\b", cmd)):
            ask("Confirm publishing: couldn't parse this command containing round.py post. Inspect it before allowing.")
        return
    if found:
        ask("\n\n---\n\n".join(format_reason(item) for item in found))


if __name__ == "__main__":
    main()
