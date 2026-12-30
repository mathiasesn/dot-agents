#!/usr/bin/env python3
"""Keep commits under the global git identity: a Claude Code hook and a Git pre-push check.

With --pre-push (run by .githooks/pre-push): read Git's ref updates on stdin and abort the push
when a commit that is on no remote-tracking ref has another author email. Otherwise print the ids of
the commits that are new to the remote (name and URL) it is given, for the content scan in .githooks/pre-push.

Without arguments, a Claude Code hook that reads its event as JSON:
SessionStart: drop a placeholder user.name/user.email (e.g. `t <a@b>`) that an agent
left in the repo's own config, and warn when no global identity is set.
PreToolUse(Bash): block `git push` when a commit it sends has another author email, and block setting a repo-level user.name/user.email (how `t <a@b>` leaks in).
"""
import codecs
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
                       errors="surrogateescape", env={**os.environ, **(env or {})})
    return r.stdout.strip() if r.returncode == 0 else None


def global_email(cwd, env=None):
    def config(*args):
        return subprocess.run(["git", "-C", cwd, "config", "--includes", *args, "user.email"],
                              capture_output=True, check=False, env={**os.environ, **(env or {})})
    r = config("-z", "--show-scope", "--get-all")
    if r.returncode == 129:  # git before 2.26 has no --show-scope
        r = config("--global")
        if r.returncode == 1:  # --global skips the XDG file when ~/.gitconfig exists
            xdg = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
            r = config("--file", os.path.join(xdg, "git", "config"))
        values = [r.stdout]
    else:
        out = r.stdout.split(b"\0")
        # -z output is scope, NUL, value, NUL: the last global value wins
        values = [value for scope, value in zip(out[::2], out[1::2]) if scope == b"global"]  # noqa: B905
    # git drops these from the email when it authors a commit
    return values[-1].strip(bytes(range(33)) + b",:;<>\"\\'").translate(None, b"\n<>") if values else b""


def commit_encoding(cwd, env=None):
    """Without a conversion, an author email keeps the bytes it has in the config."""
    return "--encoding=" + (git(cwd, "config", "i18n.commitEncoding", env=env) or "UTF-8")


# like git in a UTF-8 commit: a byte that is not UTF-8 is read as Latin-1
codecs.register_error("as-latin-1", lambda e: (e.object[e.start:e.end].decode("latin-1"), e.end))


def mismatched_labels(rows, me):
    me = me.decode("utf-8", "as-latin-1")
    return [label for label, email in rows if email.decode("utf-8", "as-latin-1") != me]


def fail(message):
    sys.exit(f"ERROR: pre-push: {message}")


def push_git(step, *args, stdin=None):
    """A push sends the original objects and the check must not fetch."""
    r = subprocess.run(["git", *args], input=stdin, capture_output=True, check=False,
                       env={**os.environ, "GIT_NO_REPLACE_OBJECTS": "1", "GIT_NO_LAZY_FETCH": "1"})
    if r.returncode:
        fail(f"{step} failed; check the repo with `git fsck`, then push again")
    return r.stdout


def pre_push(remote, url):
    lines = sys.stdin.buffer.read().split(b"\n")
    if not lines[-1]:
        lines.pop()
    if not lines:
        return
    fmt = push_git("reading the object format", "rev-parse", "--show-object-format")
    width = 64 if fmt.strip() == b"sha256" else 40
    zero, oid = b"0" * width, re.compile(rb"[0-9a-f]{%d}" % width)
    updates = []
    for line in lines:
        # from the right: the local ref is the user's own spelling, e.g. `HEAD@{1 day ago}`
        fields = line.rsplit(b" ", 3)
        if len(fields) != 4 or not (oid.fullmatch(fields[1]) and oid.fullmatch(fields[3])):
            fail("reading the ref updates failed; push with git so it supplies them")
        updates.append((fields[1], fields[3], fields[2]))
    if all(local == zero for local, _, _ in updates):
        return
    wanted = list(dict.fromkeys(o for local, old, _ in updates for o in (local, old) if o != zero))
    out = push_git("resolving the pushed objects", "cat-file", "--batch-check",
                   stdin=b"".join(o + b"^{}\n" for o in wanted))
    # "<oid> <type> <size>", or "<input> missing"
    found = {o for o, row in zip(wanted, out.split(b"\n")) if len(row.split()) == 3}  # noqa: B905
    tips, olds = [], []
    for local, old, ref in updates:
        if local != zero:
            if local not in found:
                fail("a pushed object is missing; check the repo with `git fsck`, then push again")
            # a fetch may not get other refs (a tag that differs, notes): their unknown old tip is not subtracted
            if old != zero and old not in found and ref.startswith(b"refs/heads/"):
                fail("a remote branch tip is not in this repo; run `git fetch <remote> <branch>`, then push again")
            tips.append(local)
        if old in found:
            olds.append(b"^" + old)
    revs = b"".join(rev + b"\n" for rev in tips + olds)
    out = push_git("listing the outgoing commits", "rev-list", "--stdin", commit_encoding("."),
                   "--format=%H%x00%ae", "--not", "--remotes", stdin=revs)
    # rev-list puts a `commit <oid>` line, without NUL, before each formatted one
    rows = [(commit.decode(), email) for commit, nul, email in
            (line.partition(b"\0") for line in out.split(b"\n")) if nul]
    me = global_email(".") if rows else b""
    if rows and not me:
        fail("set global user.email before pushing")
    bad = mismatched_labels(rows, me)
    if bad:
        fail("outgoing author differs from global user.email\n" + " ".join(oid[:12] for oid in bad[:10])
             + "\nInspect one with: git show -s --format='%h %ae' <id>")
    # another remote can be private, so only what this one has counts as published. Its refs say what is at
    # the URL it fetches from: a URL without a remote, or another pushurl, gets a scan of everything.
    known = ["--not", f"--remotes={remote}"] if git(".", "remote", "get-url", remote) == url else []
    out = push_git("listing the outgoing commits", "rev-list", "--stdin", *known, stdin=revs)
    sys.stdout.write(out.decode())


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
    if sys.argv[1:2] == ["--pre-push"]:
        try:
            pre_push(*sys.argv[2:4])
        except OSError:
            fail("running git failed; make sure it is installed and on PATH")
        return
    data = json.loads(sys.stdin.read() or "{}")
    cwd = data.get("cwd") or "."
    if data.get("hook_event_name") == "SessionStart":
        for scope in ("--local", "--worktree"):
            email = git(cwd, "config", scope, "user.email")
            if email and is_placeholder(email):
                git(cwd, "config", scope, "--unset", "user.email")
                git(cwd, "config", scope, "--unset", "user.name")
        if not global_email(cwd):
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
    bad, emails = [], []
    for kind, d, env, args in found:
        if kind != "push":
            continue
        if git(d, "rev-parse", "--git-dir", env=env) is None:  # dir unknown or not a repo yet
            d, env = cwd, {}
        # per push: includeIf makes the global email depend on the repo
        me = global_email(d, env)
        if not me:
            continue
        log = ["log", "--no-show-signature", commit_encoding(d, env), "--format=%h %an <%ae>%x00%ae%x00",
               "--not", "--remotes", "--not"]
        authors = git(d, *log, *pushed_revs(args), env=env)
        if authors is None:  # a rev git can't resolve: check HEAD
            authors = git(d, *log, "HEAD", env=env) or ""
        rows = (line.split("\0") for line in authors.split("\n"))
        theirs = mismatched_labels(((row[0], os.fsencode(row[1])) for row in rows if len(row) == 3), me)
        if theirs:
            bad += theirs
            emails.append(os.fsdecode(me))
    if bad:
        deny(f"Unpushed commits are not authored as {' or '.join(dict.fromkeys(emails))}:\n"
             + "\n".join(list(dict.fromkeys(bad))[:10])
             + "\nUnset any repo-level user.name/user.email, then re-author them with "
             "`git rebase -x 'git commit --amend --no-edit --reset-author' <base>`. "
             "If the user says these authors are intended, ask them to push themselves.")


if __name__ == "__main__":
    main()
