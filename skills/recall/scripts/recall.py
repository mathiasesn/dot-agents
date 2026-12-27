#!/usr/bin/env python3
"""Digest this repo's Claude Code and Codex sessions, next to its live PR and worktree state.

Usage: recall.py [--since 7d|YYYY-MM-DD|all] [--topic REGEX] [--session ID] [--limit N] [--no-live]

Run it from inside the repo. Without --session: one block per session, newest first.
With --session: that session's timeline. Read-only. Skips the current session, headless
runs and subagents, and masks likely secrets.
"""

from __future__ import annotations  # SKILL.md runs plain python3, which can be 3.9

import argparse
import contextlib
import json
import os
import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

# Log parsing and secret masking are shared with /retro.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "retro" / "scripts"))
from mine_sessions import (  # noqa: E402
    BLOCKS,
    COMMAND,
    dialog_answers,
    is_human,
    parse_since,
    redact,
    text_of,
)

ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.DOTALL)
CWD = re.compile(rb'"cwd":\s*("(?:[^"\\\n]|\\.)*")')
SMALL_TALK = re.compile(r"(?!/)\W*\w{1,3}\W*")
# Commands that only steer the tool: they ask for nothing and answer nothing.
HOUSEKEEPING = re.compile(
    r"/(?:add-dir|clear|compact|config|context|copy|cost|doctor|effort|exit|export|fast|help|hooks|ide|keybindings|login|logout|mcp|memory"
    r"|model|output-style|permissions|plugin|quit|release-notes|rename|resume|rewind|status|statusline|tasks|terminal-setup|theme|usage|vim)(?:\s.*)?",
    re.DOTALL,
)
# The feedback typed when dismissing a question dialog.
FEEDBACK = re.compile(r"the user said:\s*(.+?)(?:\n\nNote:.*)?$", re.DOTALL)
WHO = {"user": "USER", "answer": "ANSWER", "question": "ASKED, NOT ANSWERED", "agent": "agent", "summary": "SUMMARY"}
TIMELINE_CHARS = 14_000
PR_LIMIT = 100
BRANCH_LIMIT = 10
# One gh call each: other people's PRs to read, and branches to look up.
LINKED_LIMIT = 30
LOOKUP_LIMIT = 30
PR_FIELDS = "number,title,state,isDraft,headRefName,headRefOid,updatedAt"
# Slow to fetch, and only worth it for open PRs.
OPEN_FIELDS = f"{PR_FIELDS},mergeable,reviewDecision,statusCheckRollup"


@dataclass
class Session:
    id: str
    agent: str = "claude"
    title: str = ""
    note: str = ""
    events: list = field(default_factory=list)  # (timestamp, kind, text)
    branches: Counter = field(default_factory=Counter)
    files: Counter = field(default_factory=Counter)
    prs: dict = field(default_factory=dict)  # (repo, number) -> None, in order

    def hits(self, topic) -> tuple[int, int]:
        """How many of its titles, branches, files and PRs match the topic, and how many messages."""
        about = [self.title, *self.branches, *self.files, *(f"#{n}" for _, n in self.prs)]
        return sum(bool(topic.search(t)) for t in about), sum(bool(topic.search(t)) for _, _, t in self.events)


def run(*cmd: str, cwd=None) -> str | None:
    try:
        done = subprocess.run(cmd, cwd=cwd, capture_output=True, encoding="utf-8", errors="replace", timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def gh(*args: str):
    """The JSON a gh command prints, or None when it failed."""
    raw = run("gh", *args)
    return None if raw is None else json.loads(raw)


def clean(text: str, width: int, tail: bool = False) -> str:
    # Half of a split emoji is valid JSON, but can't be printed.
    text = text.encode("utf-8", "replace").decode()
    text = " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", redact(text)).split())
    if len(text) <= width:
        return text
    return "…" + text[-width:] if tail else text[:width] + "…"


def around(text: str, topic, width: int) -> str:
    """The part of text around the first match, masked before it is cut."""
    text = clean(text, len(text))
    match = topic.search(text)
    start = max(0, match.start() - width // 3) if match else 0
    return ("…" if start else "") + clean(text[start:], width)


def excerpt(text: str, topic, width: int, tail: bool = False) -> str:
    """The part on the topic when there is one, else the start (or end) of text."""
    return around(text, topic, width) if topic and topic.search(text) else clean(text, width, tail)


def worktrees() -> tuple[list[str], list[str]]:
    """Return (the checkouts, the folders of a bare repo that sessions may also run in)."""
    trees, hubs = [], []
    for block in (run("git", "worktree", "list", "--porcelain") or "").split("\n\n"):
        first, *facts = block.splitlines() or [""]
        path = first.removeprefix("worktree ")
        if "bare" in facts:
            # In the hub/.bare + hub/<branch> layout, sessions run in hub. Never take in all of $HOME.
            parent = Path(path).parent
            hubs.append(str(parent) if Path(path).name in (".bare", ".git") and parent != Path.home() else path)
        elif path:
            trees.append(path)
    trees += filter(None, [run("git", "rev-parse", "--show-toplevel")])
    return list(dict.fromkeys(trees)), hubs


def slug_of(url: str) -> str:
    match = re.search(r"[:/]([^/:]+/[^/]+?)(?:\.git)?/?$", url)
    return match[1].lower() if match else ""


def repo_slugs() -> list[str]:
    """owner/name of every remote, origin first: in a fork, the PRs belong to another remote."""
    remotes = sorted((run("git", "remote") or "").split(), key=lambda name: name != "origin")
    slugs = [slug_of(run("git", "remote", "get-url", name) or "") for name in remotes]
    return list(dict.fromkeys(filter(None, slugs)))


def inside(cwd: str, roots) -> bool:
    return any(cwd == root or cwd.startswith(root.rstrip("/") + "/") for root in roots)


def repo_path(target: str, roots, folders=()) -> str:
    """target relative to its checkout, or "" for files outside the repo (scratch files) and in .git."""
    # A session folder can be a subfolder of its checkout, so those only count when the checkout is gone.
    root = max((r for r in roots if inside(target, [r])), key=len, default="")
    root = root or min((f for f in folders if inside(target, [f])), key=len, default="")
    name = target[len(root) :].lstrip("/") if root else ""
    return "" if name.startswith(".git/") else name


def queued_message(row: dict) -> str:
    """What the user typed while the agent was working: logged as an attachment, often only there."""
    note = row.get("attachment")
    if not isinstance(note, dict) or note.get("type") != "queued_command" or note.get("commandMode") != "prompt":
        return ""
    origin = note.get("origin")
    return text_of(note.get("prompt")) if isinstance(origin, dict) and origin.get("kind") == "human" else ""


def dialog_results(rows) -> dict:
    """{tool call id: (failed, its text)} for every tool result, which is where a dismissed dialog shows."""
    out = {}
    for row in rows:
        content = (row.get("message") or {}).get("content") if row.get("type") == "user" else None
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("type") == "tool_result":
                said = block.get("content")
                out[block.get("tool_use_id")] = (bool(block.get("is_error")), said if isinstance(said, str) else text_of(said))
    return out


def dialog_events(block: dict, results: dict):
    """Yield (kind, text) for a question dialog the user dismissed or never got to."""
    failed, said = results.get(block.get("id"), (True, ""))
    # An invalid call never reached the user. Answers come from dialog_answers.
    if not failed or said.startswith("<tool_use_error>"):
        return
    asked = [q.get("question") or "" for q in block["input"].get("questions") or [] if isinstance(q, dict)]
    if feedback := FEEDBACK.search(said):
        yield "answer", f"{' / '.join(asked)} → {feedback[1]}"
    else:
        yield from (("question", question) for question in asked)


def rows_of(data: bytes):
    for line in data.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            yield row


def dated(paths) -> tuple[list, list[Path]]:
    """Return ([(modified, path)] of the logs with something in them, oldest first; those that can't be read)."""
    out, unread = [], []
    for path in paths:
        try:
            stat = path.stat()
        except OSError:
            unread.append(path)
            continue
        if stat.st_size:
            out.append((stat.st_mtime, path))
    return sorted(out), unread


def read_claude(path: Path, roots, slugs: set, since: str, seen: dict, asked: str = ""):
    """Return (session or None, its gone folders that may be ours, its gone folders with no link to us).

    asked: the --session id. Naming a session opens it even when its gone folder may not be ours.
    seen: {row id: the session it was read from}. A fork or resume copies rows, and only the first log keeps them.
    """
    data = path.read_bytes()
    cwds = set()
    for raw in set(CWD.findall(data)):
        with contextlib.suppress(ValueError):  # a damaged line
            cwds.add(json.loads(raw))
    if not any(inside(c, roots) or not os.path.isdir(c) for c in cwds):
        return None, set(), set()
    # An attended session can have headless rows too (claude -p --continue).
    rows = [r for r in rows_of(data) if r.get("entrypoint") != "sdk-cli"]
    cwds &= {r.get("cwd") for r in rows if isinstance(r.get("cwd"), str)}
    ours = {c for c in cwds if inside(c, roots)}
    gone = {c for c in cwds - ours if not os.path.isdir(c)}
    session = Session(path.stem)
    linked = {str(r.get("prRepository", "")).lower() for r in rows if r.get("type") == "pr-link"}
    maybe, unrelated = (gone, set()) if linked & slugs else (set(), gone)
    if maybe and (linked <= slugs or (asked and path.stem.startswith(asked))):
        session.note = "partly or fully in a removed folder, " + ("matched by its PRs" if linked <= slugs else "which may be another repo's")
        ours |= maybe
        maybe = set()
    results, queued, sent, custom, shared = dialog_results(rows), [], [], "", Counter()
    for row in rows:
        kind, stamp = row.get("type"), row.get("timestamp") or ""
        if kind == "ai-title":
            session.title = row.get("aiTitle") or session.title
        elif kind == "custom-title":
            custom = row.get("customTitle") or custom
        elif kind == "pr-link" and stamp >= since:
            session.prs[(str(row.get("prRepository", "")).lower(), row.get("prNumber"))] = None
        typed = queued_message(row) if kind == "attachment" else ""
        if not (typed or kind in ("user", "assistant")) or stamp < since or row.get("cwd") not in ours or row.get("isSidechain"):
            continue
        if (uid := row.get("uuid")) in seen:
            shared[seen[uid]] += 1
            continue
        if uid:
            seen[uid] = session.id
        if row.get("gitBranch"):
            session.branches[row["gitBranch"]] += 1
        content = (row.get("message") or {}).get("content")
        text = BLOCKS.sub("", typed or text_of(content)).strip()
        if typed:
            queued.append((stamp, "user", text))
        elif kind == "assistant":
            if text:
                session.events.append((stamp, "agent", text))
            for block in content if isinstance(content, list) else []:
                if block.get("type") != "tool_use":
                    continue
                if block.get("name") == "AskUserQuestion":
                    session.events += ((stamp, what, said) for what, said in dialog_events(block, results))
                elif block.get("name") in ("Edit", "Write", "NotebookEdit") and not results.get(block.get("id"), (False, ""))[0]:
                    target = block["input"].get("file_path") or block["input"].get("notebook_path") or ""
                    if name := repo_path(target, roots, ours):
                        session.files[name] += 1
        elif row.get("isCompactSummary"):
            session.events.append((stamp, "summary", text))
        elif is_human(row):
            for question, label in dialog_answers(row):
                session.events.append((stamp, "answer", f"{question} → {label}"))
            if names := COMMAND.findall(text):
                args = ARGS.search(text)
                text = f"/{names[0]} {args[1] if args else ''}".strip()
            if text and not text.startswith(("<", "[Request interrupted")):
                session.events.append((stamp, "user", text))
                if row.get("promptSource") != "typed":
                    sent.append((stamp, text))
    # A queued message can be logged a second time, as a normal message once it is delivered. The same words
    # sent earlier, or typed again later, are another message.
    for event in sorted(queued):
        if copy := next((s for s in sent if s[1] == event[2] and s[0] >= event[0]), None):
            sent.remove(copy)
        elif event[2]:
            session.events.append(event)
    session.events.sort(key=lambda e: e[0])
    session.title = custom or session.title
    if shared:
        copies = ", ".join(f"{n} with {other}" for other, n in shared.most_common(3))
        session.note = "; ".join(filter(None, [session.note, f"shares log rows, shown only there: {copies} (--session {session.id} shows them all)"]))
    return (session if session.events else None), maybe, unrelated


def read_codex(path: Path, roots, slugs: set, since: str):
    """Return (session or None, its gone folders with no link to us)."""
    with path.open("rb") as lines:
        first = next(rows_of(lines.readline()), {})
    meta = first.get("payload") or {}
    # Subagents carry a dict as source, headless runs "exec".
    if meta.get("source") == "exec" or isinstance(meta.get("source"), dict):
        return None, set()
    session, cwd = Session(meta.get("id") or path.stem, "codex"), meta.get("cwd") or ""
    if session.id == os.environ.get("CODEX_THREAD_ID"):
        return None, set()
    git, unrelated = meta.get("git") or {}, set()
    linked = slug_of(git.get("repository_url") or "") in slugs
    if branch := git.get("branch"):
        session.branches[branch] += 1
    for row in rows_of(path.read_bytes()):
        payload, stamp = row.get("payload") or {}, row.get("timestamp") or ""
        if row.get("type") == "turn_context":
            cwd = payload.get("cwd") or cwd
        if row.get("type") != "event_msg" or stamp < since:
            continue
        ours = inside(cwd, roots)
        if not ours and cwd and not os.path.isdir(cwd):
            if not linked:
                unrelated.add(cwd)
                continue
            ours, session.note = True, "partly or fully in a removed folder, matched by its remote"
        if not ours:
            continue
        kind = {"user_message": "user", "agent_message": "agent"}.get(payload.get("type"))
        if kind and (text := BLOCKS.sub("", payload.get("message") or "").strip()):
            session.events.append((stamp, kind, text))
        elif payload.get("type") == "patch_apply_end" and payload.get("success"):
            names = (repo_path(os.path.join(cwd, target), roots, [cwd]) for target in payload.get("changes") or {})
            session.files.update(filter(None, names))
    return (session if session.events else None), unrelated


def collect(since: datetime, roots, slugs: set, asked: str = ""):
    """Return (sessions, newest first; {gone folder that may be ours: session ids}; other gone folders; oldest log's date; unread logs)."""
    claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    codex = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "sessions"
    current, stamp = os.environ.get("CLAUDE_CODE_SESSION_ID"), since.strftime("%Y-%m-%dT%H:%M:%S")
    logs, unread = dated(p for p in claude.glob("*/*.jsonl") if p.stem != current)
    codex_logs, codex_unread = dated(codex.rglob("*.jsonl"))
    unread += codex_unread
    sessions, maybe, unrelated, seen = [], {}, set(), {}
    # Oldest first, so a resumed copy only adds its new rows. A session asked for by id is shown whole.
    for path in (p for modified, p in logs if modified >= since.timestamp()):
        try:
            session, gone, others = read_claude(path, roots, slugs, stamp, {} if asked and path.stem.startswith(asked) else seen, asked)
        except OSError:
            unread.append(path)
            continue
        unrelated |= others
        sessions += [session] if session else []
        for folder in gone:
            maybe.setdefault(folder, []).append(path.stem)
    for path in (p for modified, p in codex_logs if modified >= since.timestamp()):
        try:
            session, others = read_codex(path, roots, slugs, stamp)
        except OSError:
            unread.append(path)
            continue
        unrelated |= others
        sessions += [session] if session else []
    # One line each, so a topic of several words also matches across line breaks.
    for session in sessions:
        session.title = " ".join(session.title.split())
        session.events = [(at, kind, " ".join(text.split())) for at, kind, text in session.events]
    oldest = logs[0][0] if logs else None
    return sorted(sessions, key=lambda s: s.events[-1][0], reverse=True), maybe, unrelated - maybe.keys(), oldest, unread


def pr_names(session: Session, slug: str) -> str:
    return ", ".join(f"#{n}" if repo == slug else f"{repo}#{n}" for repo, n in session.prs)


def open_questions(session: Session) -> list[str]:
    """The question dialogs nothing came after: the user has the next move."""
    replied = max((i for i, e in enumerate(session.events) if e[1] in ("user", "answer") and not HOUSEKEEPING.fullmatch(e[2])), default=-1)
    return [f"- {at[5:16]} {WHO[kind]}: {clean(text, 240)}" for at, kind, text in session.events[replied + 1 :] if kind == "question"]


def digest(session: Session, topic, slug: str) -> str:
    human = [e for e in session.events if e[1] in ("user", "answer") and not (SMALL_TALK.fullmatch(e[2]) or HOUSEKEEPING.fullmatch(e[2]))]
    # What it set out to do, what it says on the topic, and the last word.
    matching = [e for e in human if topic and topic.search(e[2])]
    keep = {id(e) for e in human[:1] + matching[-5:] + human[-3:]}
    first, last = session.events[0][0], session.events[-1][0]
    head = f"### {session.id} ({session.agent}) {first[:16]} → {last[:16]}  {clean(session.title, 100)}"
    facts = [
        ("branches", ", ".join(b for b, _ in session.branches.most_common(4))),
        ("PRs", pr_names(session, slug)),
        ("edited", ", ".join(f for f, _ in session.files.most_common(6))),
        ("topic", "{} titles/branches/files/PRs, {} messages".format(*session.hits(topic)) if topic else ""),
        ("note", session.note),
    ]
    out = [head, *(f"{name}: {clean(value, 300)}" for name, value in facts if value)]
    out += [f"- {at[5:16]} {WHO[kind]}: {excerpt(text, topic, 240)}" for at, kind, text in (e for e in human if id(e) in keep)]
    if skipped := len(human) - len(keep):
        out.append(f"  ({skipped} more user messages)")
    said = [e for e in session.events if e[1] == "agent"]
    closing = said[-1] if said else None
    if topic and (on_topic := next((e for e in reversed(said[:-1]) if topic.search(e[2])), None)):
        out.append(f"- {on_topic[0][5:16]} agent on the topic: {around(on_topic[2], topic, 400)}")
    if closing:
        out.append(f"- {closing[0][5:16]} agent's last words: {clean(closing[2], 500, tail=True)}")
    # A short reply ("no") to those last words.
    spoke = max((i for i, e in enumerate(session.events) if e[1] == "agent"), default=-1)
    for at, kind, text in session.events[spoke + 1 :]:
        if kind in ("user", "answer") and SMALL_TALK.fullmatch(text):
            out.append(f"- {at[5:16]} {WHO[kind]} (after that): {clean(text, 240)}")
    return "\n".join(out + open_questions(session))


def timeline(session: Session, topic) -> str:
    events, lines = session.events, []
    for i, (at, kind, text) in enumerate(events):
        if topic and not topic.search(text):
            continue
        # Between two user messages, only the agent's closing message says what came of it.
        if not topic and kind == "agent" and i + 1 < len(events) and events[i + 1][1] == "agent":
            continue
        width = {"summary": 4000, "agent": 700}.get(kind, 500)
        lines.append(f"- {at[5:16]} {WHO[kind]}: {excerpt(text, topic, width, tail=kind == 'agent')}")
    kept, size = [], 0
    for line in reversed(lines):
        size += len(line)
        if size > TIMELINE_CHARS:
            kept.append(f"({len(lines) - len(kept)} earlier entries left out; narrow with --topic or --since)")
            break
        kept.append(line)
    head = [f"### {session.id} ({session.agent})  {clean(session.title, 100)}", *([f"note: {session.note}"] if session.note else [])]
    return "\n".join([*head, *reversed(kept)])


def unpushed(ref: str, branch: str, heads: set, lookups, cwd=None) -> int | None:
    """How many commits of ref are on no remote and in no PR, which keeps them after its branch is deleted. None: git failed.

    heads: the last commit of every PR already read. lookups: runs out when no more branches may be looked up on GitHub.
    """

    def missing(*held):
        listed = run("git", "rev-list", ref, "--not", "--remotes", *held, cwd=cwd)
        return None if listed is None else listed.split()

    commits = missing()
    if commits is None:
        # A new repo's branch has no commits yet.
        name = run("git", "symbolic-ref", "-q", "HEAD", cwd=cwd) if ref == "HEAD" else None
        return 0 if name and run("git", "for-each-ref", name, cwd=cwd) == "" else None
    if held := [c for c in commits if c in heads]:
        commits = missing(*held)
    # An older PR, or an earlier one from a branch name used twice.
    if commits and branch and next(lookups, None) is not None:
        prs = gh("pr", "list", "--head", branch, "--state", "all", "--limit", "20", "--json", "headRefOid,commits") or []
        if held := [c for c in commits if c in {pr["headRefOid"] for pr in prs}]:
            commits = missing(*held)
        if commits:
            commits = set(commits) - {c["oid"] for pr in prs for c in pr["commits"]}
    return None if commits is None else len(commits)


def live_worktrees(trees, prs) -> list[str]:
    # Only the user's own PRs: anyone's fork can have a branch with the same name.
    by_branch = {pr["headRefName"]: pr for pr in reversed(prs or []) if "author" not in pr}

    heads = {pr["headRefOid"] for pr in prs or []}
    lookups = iter(range(LOOKUP_LIMIT if prs is not None else 0))

    def facts(branch, ahead):
        pr = by_branch.get(branch)
        count = "unpushed commits NOT checked" if ahead is None else f"{ahead} commits on no remote"
        return count, f"; PR #{pr['number']} {pr['state'].lower()}" if pr else ""

    out, checked, loose = [], set(), 0
    for tree in trees:
        if not os.path.isdir(tree):
            continue
        branch = run("git", "branch", "--show-current", cwd=tree) or ""
        checked.add(branch)
        # Without its optional lock, git status never gets in the way of an agent committing there.
        status = run("git", "--no-optional-locks", "-c", "core.quotePath=false", "status", "--porcelain", cwd=tree)
        if status is None:
            out.append(f"- {redact(tree)}: git status failed, uncommitted and unpushed work NOT checked")
            continue
        changed = [redact(line.split(maxsplit=1)[-1]) for line in status.splitlines()]
        ahead = unpushed("HEAD", branch, heads, lookups, tree)
        if changed or ahead != 0:
            names = f" ({', '.join(changed[:4])}{', …' if len(changed) > 4 else ''})" if changed else ""
            count, label = facts(branch, ahead)
            out.append(f"- {redact(tree)} [{redact(branch) or 'detached'}]: {len(changed)} uncommitted{names}, {count}{label}")
    refs = run("git", "for-each-ref", "--sort=-committerdate", "--format=%(refname:lstrip=2)%09%(committerdate:short)", "refs/heads")
    if refs is None:
        out.append("- branches without a worktree: unpushed commits NOT checked, git for-each-ref failed")
    for branch, _, date in (line.partition("\t") for line in (refs or "").splitlines()):
        if branch in checked or (ahead := unpushed(f"refs/heads/{branch}", branch, heads, lookups)) == 0:
            continue
        if loose == BRANCH_LIMIT:
            out.append("- older branches have unpushed commits too: git log --branches --not --remotes")
            break
        loose += 1
        count, label = facts(branch, ahead)
        out.append(f"- branch {redact(branch)}, not checked out: {count}, last one {date}{label}")
    if prs is not None and next(lookups, None) is None:
        out.append(f"- only {LOOKUP_LIMIT} branches were looked up on GitHub: others above may be in a merged PR")
    return out or ["- every worktree and branch is clean and pushed"]


def pr_line(pr: dict) -> str:
    checks = Counter((c.get("conclusion") or c.get("state") or c.get("status") or "?").lower() for c in pr.get("statusCheckRollup") or [])
    state = "draft" if pr["isDraft"] and pr["state"] == "OPEN" else pr["state"].lower()
    facts = [f"updated {pr['updatedAt'][:10]}"]
    if author := (pr.get("author") or {}).get("login"):
        facts.insert(0, f"by {author}")
    if pr["state"] == "OPEN" and "mergeable" in pr:
        facts += [pr["mergeable"].lower(), (pr["reviewDecision"] or "no review decision").lower().replace("_", " ")]
        facts += [f"checks: {', '.join(f'{n} {k}' for k, n in checks.items()) or 'none'}"]
    return f"- #{pr['number']} {state} [{redact(pr['headRefName'])}] {clean(pr['title'], 100)} ({'; '.join(facts)})"


def fetch_prs(numbers=frozenset()) -> list | None:
    """The user's own PRs, plus those in numbers whoever wrote them (these carry an author). None when gh failed."""
    mine = ("pr", "list", "--author", "@me", "--limit", str(PR_LIMIT))
    recent = gh(*mine, "--state", "all", "--json", PR_FIELDS)
    still_open = None if recent is None else gh(*mine, "--state", "open", "--json", OPEN_FIELDS)
    if still_open is None:
        return None
    prs = {pr["number"]: pr for pr in [*recent, *still_open]}
    for number in sorted(numbers - prs.keys(), reverse=True)[:LINKED_LIMIT]:
        if pr := gh("pr", "view", str(number), "--json", f"{OPEN_FIELDS},author"):
            prs[number] = pr
    return sorted(prs.values(), key=lambda pr: pr["number"], reverse=True)


def live_prs(fetched, numbers: set, topic, since: str) -> list[str]:
    if fetched is None:
        return ["- gh failed: PR state NOT checked"]

    def wanted(pr):
        if pr["number"] in numbers:
            return True
        if topic:
            return bool(topic.search(f"{pr['title']} {pr['headRefName']}"))
        return pr["state"] == "OPEN" or pr["updatedAt"] >= since

    out = [pr_line(pr) for pr in fetched if wanted(pr)] or ["- none"]
    if missing := sorted(numbers - {pr["number"] for pr in fetched}):
        out.append(f"- not read, check by hand: {', '.join(f'#{n}' for n in missing)}")
    if sum("author" not in pr for pr in fetched) >= PR_LIMIT:
        out.append(f"- only your {PR_LIMIT} newest PRs and your open ones were read; search older ones with gh pr list --search")
    return out


def natural(value: str) -> int:
    if (number := int(value)) < 0:
        raise ValueError(value)
    return number


def main(argv=None) -> int:
    now = datetime.now(timezone.utc)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    ap.add_argument("--since", type=lambda v: epoch if v == "all" else parse_since(v, now), default="7d")
    ap.add_argument("--topic", default="", help="case-insensitive regex; join other names with |")
    ap.add_argument("--session", default="", help="a session id, or the start of one")
    ap.add_argument("--limit", type=natural, default=10, help="sessions shown in full; the rest get one line")
    ap.add_argument("--no-live", action="store_true", help="skip PR and worktree state")
    args = ap.parse_args(argv)
    try:
        topic = re.compile(args.topic, re.IGNORECASE) if args.topic else None
    except re.error as e:
        ap.error(f"--topic is not a valid regex: {e}")
    (trees, hubs), slugs = worktrees(), repo_slugs()
    roots = trees + hubs
    if not roots:
        print("not in a git repo: run this from the repo to recall", file=sys.stderr)
        return 2

    sessions, maybe, unrelated, oldest, unread = collect(args.since, roots, set(slugs), args.session)
    if args.session:
        found = [s for s in sessions if s.id.startswith(args.session)]
        print("\n\n".join(timeline(s, topic) for s in found) or f"no session {args.session} from this repo in the window")
        return 0 if found else 1

    # The repo whose PRs gh lists. With one remote there is nothing to ask.
    slug = slugs[0] if slugs else ""
    if len(slugs) > 1 and not args.no_live:
        slug = (gh("repo", "view", "--json", "nameWithOwner") or {}).get("nameWithOwner", slug).lower()

    shown = [s for s in sessions if any(s.hits(topic))] if topic else sessions
    start = "all logs" if args.since == epoch else f"since {args.since:%Y-%m-%d}"
    print(f"# {slug or roots[0]}, {start} (times are UTC): {len(shown)} sessions" + (f" on the topic, of {len(sessions)}" if topic else ""))
    if oldest is None:
        print("NO CLAUDE LOGS FOUND besides this session: Claude Code's history was not checked")
    elif oldest > args.since.timestamp():
        print(f"LOGS START {datetime.fromtimestamp(oldest, timezone.utc):%Y-%m-%d}: anything earlier is only in git and PR history")
    if unread:
        print(f"{len(unread)} logs could not be read, so NOT checked: {', '.join(clean(str(p), 200) for p in unread[:3])}")
    # With a topic, the sessions most about it get the space, however old they are.
    ranked = sorted(shown, key=lambda s: s.hits(topic), reverse=True) if topic else shown
    full = {id(s) for s in ranked[: args.limit]}
    for session in shown:
        if id(session) in full:
            print("\n" + digest(session, topic, slug))
    if rest := [s for s in shown if id(s) not in full]:
        print(f"\n## {len(rest)} {'less relevant' if topic else 'older'} sessions, titles and open questions only (--session ID opens one)")
        for s in rest:
            print(f"- {s.id} {s.events[-1][0][:10]} {clean(s.title, 100)} {pr_names(s, slug)}".rstrip(), *(f"  {line}" for line in open_questions(s)), sep="\n")
    if maybe:
        print("\n## Gone folders that may be this repo's (work done in them is NOT above)")
        for folder, ids in sorted(maybe.items())[:10]:
            print(f"- {clean(folder, 300)} ({len(ids)} sessions, e.g. {ids[-1]})")
        if len(maybe) > 10:
            print(f"- and {len(maybe) - 10} more")
    if unrelated:
        print(f"\n{len(unrelated)} other gone folders were left out: nothing links their sessions to this repo")
        name = re.escape(slug.split("/")[-1] or Path(roots[0]).name)
        if alike := sorted(f for f in unrelated if re.search(rf"(?<![A-Za-z0-9]){name}(?![A-Za-z0-9])", f, re.IGNORECASE)):
            print(f"{len(alike)} of them have its name in their path: {', '.join(clean(f, 200) for f in alike[:5])}{', …' if len(alike) > 5 else ''}")
    if not args.no_live:
        numbers = {n for s in shown for repo, n in s.prs if repo == slug and isinstance(n, int)}
        prs = fetch_prs(numbers)
        print("\n## Live now: worktrees and branches", *live_worktrees(trees, prs), sep="\n")
        print("\n## Live now: PRs (yours, and those the sessions linked)", *live_prs(prs, numbers, topic, args.since.strftime("%Y-%m-%d")), sep="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
