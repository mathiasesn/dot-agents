#!/usr/bin/env python3
"""Claude Code hook: keep commits under the global git identity.

SessionStart: drop a placeholder user.name/user.email (e.g. `t <a@b>`) that an agent
left in the repo's own config, and warn when no global identity is set.
PreToolUse(Bash): block `git push` when an unpushed commit has another author email,
and block setting a repo-level user.name/user.email (the way `t <a@b>` leaks in).
"""
import json
import os
import re
import shlex
import subprocess
import sys


def git(cwd, *args):
    r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, check=False)
    return r.stdout.strip()


def is_placeholder(email):
    return not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", email or "", re.IGNORECASE)


def deny(reason):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny",
        "permissionDecisionReason": reason}}))


def push_repo(cwd, cmd, push):
    """The repo a push runs in: its `-C <dir>`, else the `cd`s before it, from cwd."""
    seg = cmd[:push.end()]
    seg = seg[max(seg.rfind(c) for c in ";&|\n") + 1:]
    m = re.search(r"\s-C\s+(\S+)", seg)
    dirs = [m.group(1)] if m else re.findall(r"(?:^|[;&|(]|\n)\s*cd\s+(\S+)", cmd[:push.start()])
    for d in dirs:  # ponytail: no $VARS or cd -, add if pushes from those show up
        cwd = os.path.join(cwd, os.path.expanduser(shlex.split(d)[0]))
    return cwd


def main():
    data = json.load(sys.stdin)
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
    cmd = data.get("tool_input", {}).get("command", "")
    for seg in re.split(r"[;&|\n]", cmd):
        if (re.search(r"\bgit\b.*\bconfig\b.*\buser\.(name|email)\s+[^-\s]", seg)
                and "--global" not in seg):
            deny("Don't set user.name/user.email in a repo's config: it leaks into the user's "
                 "commits. In a throwaway repo, pass it per command: "
                 "`git -c user.name=t -c user.email=t@example.invalid commit ...`.")
            return
    push = re.search(r"\bgit\b[^;&|\n]*\bpush\b", cmd)
    if not push or not me:
        return
    repo = push_repo(cwd, cmd, push)
    authors = git(repo, "log", "--format=%h %an <%ae>", "HEAD", "--not", "--remotes")
    bad = [line for line in authors.splitlines() if not line.endswith(f"<{me}>")]
    if bad:
        deny(f"Unpushed commits are not authored as {me}:\n" + "\n".join(bad[:10])
             + "\nUnset any repo-level user.name/user.email, then re-author them with "
             "`git rebase -x 'git commit --amend --no-edit --reset-author' <base>`. "
             "If the user says these authors are intended, ask them to push themselves.")


if __name__ == "__main__":
    main()
