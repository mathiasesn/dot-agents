#!/usr/bin/env python3
"""Claude Code hook: keep commits under the global git identity.

SessionStart: drop a placeholder user.name/user.email (e.g. `t <a@b>`) that an agent
left in the repo's own config, and warn when no global identity is set.
PreToolUse(Bash): block `git push` when an unpushed commit has another author email.
"""
import json
import re
import subprocess
import sys


def git(cwd, *args):
    r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, check=False)
    return r.stdout.strip()


def is_placeholder(email):
    return not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", email or "", re.IGNORECASE)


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
    if not re.search(r"\bgit\b.*\bpush\b", cmd) or not me:
        return
    authors = git(cwd, "log", "--format=%h %an <%ae>", "HEAD", "--not", "--remotes")
    bad = [line for line in authors.splitlines() if not line.endswith(f"<{me}>")]
    if bad:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": (
                f"Unpushed commits are not authored as {me}:\n" + "\n".join(bad[:10])
                + "\nUnset any repo-level user.name/user.email, then re-author them with "
                "`git rebase -x 'git commit --amend --no-edit --reset-author' <base>`. "
                "If the user says these authors are intended, ask them to push themselves."),
        }}))


if __name__ == "__main__":
    main()
