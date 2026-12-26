#!/usr/bin/env python3
"""Digest this repo's Claude Code and Codex sessions, next to its live PR and worktree state.

Usage: recall.py [--since 7d|YYYY-MM-DD|all] [--topic REGEX] [--session ID] [--limit N] [--no-live]

Run it from inside the repo. Without --session: one block per session, newest first.
With --session: that session's timeline. Read-only. Skips the current session, headless
runs and subagents, and masks likely secrets.
"""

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
SMALL_TALK = re.compile(r"\W*(?:\w{1,3}|/(?:compact|clear|exit|model|resume|context|usage|cost)\b.*)\W*", re.DOTALL)
# The feedback typed when dismissing a question dialog.
FEEDBACK = re.compile(r"the user said:\s*(.+?)(?:\n\nNote:.*)?$", re.DOTALL)
WHO = {"user": "USER", "answer": "ANSWER", "question": "ASKED, NOT ANSWERED", "agent": "agent", "summary": "SUMMARY"}
TIMELINE_CHARS = 14_000
PR_LIMIT = 100
BRANCH_LIMIT = 10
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


def recent(paths, since: datetime) -> list[Path]:
    """Files touched in the window, oldest first, so a resumed copy only adds its new rows."""
    dated = [(p.stat().st_mtime, p) for p in paths]
    return [p for mtime, p in sorted(dated) if mtime >= since.timestamp()]


def read_claude(path: Path, roots, slugs: set, since: str, seen: set, asked: str = ""):
    """Return (session or None, its gone folders that may be ours, its gone folders with no link to us).

    asked: the --session id. Naming a session opens it even when its gone folder may not be ours.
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
    results, queued = dialog_results(rows), []
    for row in rows:
        kind, stamp = row.get("type"), row.get("timestamp") or ""
        if kind == "ai-title":
            session.title = row.get("aiTitle") or session.title
        elif kind == "pr-link" and stamp >= since:
            session.prs[(str(row.get("prRepository", "")).lower(), row.get("prNumber"))] = None
        typed = queued_message(row) if kind == "attachment" else ""
        if not (typed or kind in ("user", "assistant")) or stamp < since or row.get("cwd") not in ours or row.get("isSidechain"):
            continue
        if (uid := row.get("uuid")) in seen:
            continue
        if uid:
            seen.add(uid)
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
                elif block.get("name") in ("Edit", "Write", "NotebookEdit"):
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
    # Some queued messages are logged a second time, as a normal message.
    said = {text for _, kind, text in session.events if kind == "user"}
    session.events += (e for e in queued if e[2] and e[2] not in said)
    session.events.sort(key=lambda e: e[0])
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
    """Return (sessions, newest first; {gone folder that may be ours: session ids}; other gone folders; oldest log's date)."""
    claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    codex = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "sessions"
    current, stamp = os.environ.get("CLAUDE_CODE_SESSION_ID"), since.strftime("%Y-%m-%dT%H:%M:%S")
    logs = [p for p in claude.glob("*/*.jsonl") if p.stem != current]
    sessions, maybe, unrelated, seen = [], {}, set(), set()
    for path in recent(logs, since):
        session, gone, others = read_claude(path, roots, slugs, stamp, seen, asked)
        unrelated |= others
        sessions += [session] if session else []
        for folder in gone:
            maybe.setdefault(folder, []).append(path.stem)
    for path in recent(codex.rglob("*.jsonl"), since):
        session, others = read_codex(path, roots, slugs, stamp)
        unrelated |= others
        sessions += [session] if session else []
    oldest = min((p.stat().st_mtime for p in logs), default=None)
    return sorted(sessions, key=lambda s: s.events[-1][0], reverse=True), maybe, unrelated - maybe.keys(), oldest


def pr_names(session: Session, slug: str) -> str:
    return ", ".join(f"#{n}" if repo == slug else f"{repo}#{n}" for repo, n in session.prs)


def digest(session: Session, topic, slug: str) -> str:
    human = [e for e in session.events if e[1] in ("user", "answer") and not SMALL_TALK.fullmatch(e[2])]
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
    # Who has the next move: a short reply ("no") to those last words, or a dialog nothing came after.
    spoke = max((i for i, e in enumerate(session.events) if e[1] == "agent"), default=-1)
    replied = max((i for i, e in enumerate(session.events) if e[1] in ("user", "answer") and not e[2].startswith("/")), default=-1)
    for i, (at, kind, text) in enumerate(session.events):
        if i > replied and kind == "question":
            out.append(f"- {at[5:16]} {WHO[kind]}: {clean(text, 240)}")
        elif i > spoke and kind in ("user", "answer") and SMALL_TALK.fullmatch(text) and not text.startswith("/"):
            out.append(f"- {at[5:16]} {WHO[kind]} (after that): {clean(text, 240)}")
    return "\n".join(out)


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


def unpushed(ref: str, pr, cwd=None) -> int:
    """How many commits of ref are on no remote and not in its PR either, which keeps them after its branch is deleted."""
    commits = (run("git", "rev-list", ref, "--not", "--remotes", cwd=cwd) or "").split()
    if not commits or not pr:
        return len(commits)
    if commits[0] == pr.get("headRefOid"):
        return 0
    held = {c["oid"] for c in (gh("pr", "view", str(pr["number"]), "--json", "commits") or {}).get("commits", [])}
    return len(set(commits) - held)


def live_worktrees(trees, prs) -> list[str]:
    # Only the user's own PRs: anyone's fork can have a branch with the same name.
    by_branch = {pr["headRefName"]: pr for pr in reversed(prs or []) if "author" not in pr}

    def label(branch):
        pr = by_branch.get(branch)
        return f"; PR #{pr['number']} {pr['state'].lower()}" if pr else ""

    out, checked, loose = [], set(), 0
    for tree in trees:
        if not os.path.isdir(tree):
            continue
        branch = run("git", "branch", "--show-current", cwd=tree) or "detached"
        checked.add(branch)
        status = run("git", "-c", "core.quotePath=false", "status", "--porcelain", cwd=tree)
        if status is None:
            out.append(f"- {tree}: git status failed")
            continue
        changed = [line.split(maxsplit=1)[-1] for line in status.splitlines()]
        ahead = unpushed("HEAD", by_branch.get(branch), tree)
        if changed or ahead:
            names = f" ({', '.join(changed[:4])}{', …' if len(changed) > 4 else ''})" if changed else ""
            out.append(f"- {tree} [{branch}]: {len(changed)} uncommitted{names}, {ahead} commits on no remote{label(branch)}")
    refs = run("git", "for-each-ref", "--sort=-committerdate", "--format=%(refname:lstrip=2)%09%(committerdate:short)", "refs/heads")
    for branch, _, date in (line.partition("\t") for line in (refs or "").splitlines()):
        if branch in checked or not (ahead := unpushed(f"refs/heads/{branch}", by_branch.get(branch))):
            continue
        if loose == BRANCH_LIMIT:
            out.append("- older branches have unpushed commits too: git log --branches --not --remotes")
            break
        loose += 1
        out.append(f"- branch {branch}, not checked out: {ahead} commits on no remote, last one {date}{label(branch)}")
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
    return f"- #{pr['number']} {state} [{pr['headRefName']}] {clean(pr['title'], 100)} ({'; '.join(facts)})"


def fetch_prs(numbers=frozenset()) -> list | None:
    """The user's own PRs, plus those in numbers whoever wrote them (these carry an author). None when gh failed."""
    mine = ("pr", "list", "--author", "@me", "--limit", str(PR_LIMIT))
    recent = gh(*mine, "--state", "all", "--json", PR_FIELDS)
    still_open = None if recent is None else gh(*mine, "--state", "open", "--json", OPEN_FIELDS)
    if still_open is None:
        return None
    prs = {pr["number"]: pr for pr in [*recent, *still_open]}
    for number in numbers - prs.keys():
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
        out.append(f"- could not be read, check by hand: {', '.join(f'#{n}' for n in missing)}")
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

    sessions, maybe, unrelated, oldest = collect(args.since, roots, set(slugs), args.session)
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
    # With a topic, the sessions most about it get the space, however old they are.
    ranked = sorted(shown, key=lambda s: s.hits(topic), reverse=True) if topic else shown
    full = {id(s) for s in ranked[: args.limit]}
    for session in shown:
        if id(session) in full:
            print("\n" + digest(session, topic, slug))
    if rest := [s for s in shown if id(s) not in full]:
        print(f"\n## {len(rest)} {'less relevant' if topic else 'older'} sessions, titles only (--session ID opens one)")
        for s in rest:
            print(f"- {s.id} {s.events[-1][0][:10]} {clean(s.title, 100)} {pr_names(s, slug)}".rstrip())
    if maybe:
        print("\n## Gone folders that may be this repo's (work done in them is NOT above)")
        for folder, ids in sorted(maybe.items())[:10]:
            print(f"- {clean(folder, 300)} ({len(ids)} sessions, e.g. {ids[-1]})")
        if len(maybe) > 10:
            print(f"- and {len(maybe) - 10} more")
    if unrelated:
        print(f"\n{len(unrelated)} other gone folders were left out: nothing links their sessions to this repo")
    if not args.no_live:
        numbers = {n for s in shown if id(s) in full for repo, n in s.prs if repo == slug and isinstance(n, int)}
        prs = fetch_prs(numbers)
        print("\n## Live now: worktrees and branches", *live_worktrees(trees, prs), sep="\n")
        print("\n## Live now: PRs (yours, and those the sessions linked)", *live_prs(prs, numbers, topic, args.since.strftime("%Y-%m-%d")), sep="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
