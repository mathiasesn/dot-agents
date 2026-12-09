#!/usr/bin/env python3
"""Claude Code hook: keep commits under the global git identity.

SessionStart: drop a placeholder user.name/user.email (e.g. `t <a@b>`) that an agent
left in the repo's own config, and warn when no global identity is set.
PreToolUse(Bash): block `git push` when a commit it sends has another author email, and block setting a repo-level user.name/user.email (how `t <a@b>` leaks in).
"""
import json
import os
import re
import shlex
import subprocess
import sys

SEPARATORS = {";", "&", "&&", "|", "||", "|&", ";;", "\n", "(", ")", "{", "}"}
PREFIXES = {"if", "then", "else", "elif", "do", "while", "until", "!", "time", "command",
            "exec", "nohup", "sudo", "xargs", "env"}
# git options that take a separate value (`-C` is handled on its own)
GIT_VALUE_OPTS = {"-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env"}
CONFIG_SKIP = {"--global", "--system", "--get", "--get-all", "--get-regexp", "--get-urlmatch",
               "--unset", "--unset-all", "--list", "-l", "--edit", "-e", "get", "unset", "list",
               "--remove-section", "--rename-section"}


def git(cwd, *args, env=None):
    r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, check=False,
                       env={**os.environ, **(env or {})})
    return r.stdout.strip() if r.returncode == 0 else None


def is_placeholder(email):
    return not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", email or "", re.IGNORECASE)


def deny(reason):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny",
        "permissionDecisionReason": reason}}))


def tokens(cmd):
    # ponytail: heredoc bodies are read as commands, fine while that only adds denies
    lex = shlex.shlex(cmd, posix=True, punctuation_chars="();<>|&\n")
    lex.whitespace, lex.whitespace_split, lex.commenters = " \t\r", True, ""
    return list(lex)


def join(base, path):
    return os.path.normpath(os.path.join(base, os.path.expandvars(os.path.expanduser(path))))


def scan(cmd, cwd, found):
    """Append (kind, dir, env, args) for each `git push` / `git config` in cmd, tracking cd."""
    stack, cmd_start, i, toks = [], True, 0, tokens(cmd)
    while i < len(toks):
        t = toks[i]
        if t in SEPARATORS:
            if t == "(":
                stack.append(cwd)
            elif t == ")" and stack:
                cwd = stack.pop()
            cmd_start, i = True, i + 1
            continue
        if not cmd_start:
            i += 1
            continue
        cmd_start = False
        j, env = i, {}
        while j < len(toks) and toks[j] not in SEPARATORS and (
                toks[j] in PREFIXES or re.match(r"\w+=", toks[j])):
            k, _, v = toks[j].partition("=")
            if k in ("GIT_DIR", "GIT_WORK_TREE"):
                env[k] = join(cwd, v)
            j += 1
        end = next((k for k in range(j, len(toks)) if toks[k] in SEPARATORS), len(toks))
        word, args = (toks[j], toks[j + 1:end]) if j < end else ("", [])
        args = args[:next((k for k, a in enumerate(args) if a.startswith("#")), len(args))]
        if word in ("cd", "pushd"):
            dest = next((a for a in args if a == "-" or not a.startswith("-")), "~")
            # ponytail: `cd -` and unset $VARS resolve to a non-repo; push then falls back to cwd
            cwd = join(cwd, dest)
        elif word in ("sh", "bash", "zsh") and "-c" in args[:-1]:
            scan(args[args.index("-c") + 1], cwd, found)
        elif word == "git":
            d, k = cwd, 0
            while k < len(args) and args[k].startswith("-"):
                a = args[k]
                if a == "-C" and k + 1 < len(args):
                    d, k = join(d, args[k + 1]), k + 1
                elif a in GIT_VALUE_OPTS and k + 1 < len(args):
                    if a in ("--git-dir", "--work-tree"):
                        env["GIT_DIR" if a == "--git-dir" else "GIT_WORK_TREE"] = join(d, args[k + 1])
                    k += 1
                elif a.startswith(("--git-dir=", "--work-tree=")):
                    name, _, v = a.partition("=")
                    env["GIT_DIR" if name == "--git-dir" else "GIT_WORK_TREE"] = join(d, v)
                k += 1
            if k < len(args) and args[k] in ("push", "config"):
                found.append((args[k], d, env, args[k + 1:]))
        i = end


def identity_write(args):
    """True when `git config <args>` sets user.name/user.email outside --global/--system."""
    if any(a in CONFIG_SKIP for a in args):
        return False
    pos, opts_done = [], False
    for a in args:
        if a == "--" and not opts_done:
            opts_done = True
        elif opts_done or not a.startswith("-"):
            pos.append(a)
    if pos[:1] == ["set"]:
        pos = pos[1:]
    return len(pos) >= 2 and pos[0].lower() in ("user.name", "user.email")


def pushed_revs(args):
    """The local revs a `git push <args>` sends (HEAD when it names none)."""
    revs, pos, skip = [], [], False
    for a in args:
        if skip:
            skip = False
        elif a in ("--all", "--branches", "--mirror"):
            revs.append("--branches")
        elif a == "--tags":
            revs.append("--tags")
        elif a in ("-o", "--push-option", "--repo", "--receive-pack", "--exec"):
            skip = True
        elif not a.startswith("-"):
            pos.append(a)
    for spec in pos[1:]:
        src = spec.lstrip("+").partition(":")[0]
        if src:
            revs.append(src)
    return revs or ["HEAD"]


def main():
    data = json.loads(sys.stdin.read() or "{}")
    cwd = data.get("cwd") or "."
    me = git(cwd, "config", "--global", "user.email")
    if data.get("hook_event_name") == "SessionStart":
        for scope in ("--local", "--worktree"):
            email = git(cwd, "config", scope, "user.email")
            if email and is_placeholder(email):
                git(cwd, "config", scope, "--unset", "user.email")
                git(cwd, "config", scope, "--unset", "user.name")
        if not me:
            print("No global git identity is set. Ask the user for their name and email and run "
                  "`git config --global user.name/user.email` before committing.")
        return
    cmd = str((data.get("tool_input") or {}).get("command") or "")
    found = []
    try:
        scan(cmd, cwd, found)
    except ValueError:  # unbalanced quotes: the shell would reject it too
        if re.search(r"\bpush\b|\buser\.(name|email)\b", cmd):
            deny("Couldn't parse this command to check the git identity. Run the git push or "
                 "git config as its own Bash call.")
        return
    if any(kind == "config" and identity_write(args) for kind, _, _, args in found):
        deny("Don't set user.name/user.email in a repo's config: it leaks into the user's "
             "commits. In a throwaway repo, pass it per command: "
             "`git -c user.name=t -c user.email=t@example.invalid commit ...`.")
        return
    if not me:
        return
    bad = []
    for kind, d, env, args in found:
        if kind != "push":
            continue
        if git(d, "rev-parse", "--git-dir", env=env) is None:  # dir unknown or not a repo yet
            d, env = cwd, {}
        log = ["log", "--format=%h %an <%ae>", "--not", "--remotes", "--not"]
        authors = git(d, *log, *pushed_revs(args), env=env)
        if authors is None:  # a rev git can't resolve: check HEAD
            authors = git(d, *log, "HEAD", env=env) or ""
        bad += [line for line in authors.splitlines() if not line.endswith(f"<{me}>")]
    if bad:
        deny(f"Unpushed commits are not authored as {me}:\n" + "\n".join(list(dict.fromkeys(bad))[:10])
             + "\nUnset any repo-level user.name/user.email, then re-author them with "
             "`git rebase -x 'git commit --amend --no-edit --reset-author' <base>`. "
             "If the user says these authors are intended, ask them to push themselves.")


if __name__ == "__main__":
    main()
