#!/usr/bin/env python3
"""Digest this repo's Claude Code and Codex sessions, next to its live PR and worktree state.

Usage: recall.py [--since 7d|YYYY-MM-DD|all] [--topic REGEX] [--session ID] [--limit N] [--no-live]

Run it from inside the repo. Without --session: one block per session, newest first.
With --session: that session's timeline. Read-only. Skips the current session, headless
runs and subagents, and masks likely secrets.
"""

import argparse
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
CWD = re.compile(rb'"cwd":\s*("(?:[^"\\]|\\.)*")')
SMALL_TALK = re.compile(r"\W*(?:\w{1,3}|/(?:compact|clear|exit|model|resume|context|usage|cost)\b.*)\W*", re.DOTALL)
WHO = {"user": "USER", "answer": "ANSWER", "agent": "agent", "summary": "SUMMARY"}
TIMELINE_CHARS = 14_000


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
        done = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def clean(text: str, width: int, tail: bool = False) -> str:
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


def worktrees() -> list[str]:
    out = run("git", "worktree", "list", "--porcelain") or ""
    paths = [line[9:] for line in out.splitlines() if line.startswith("worktree ")]
    return list(dict.fromkeys([*paths, *filter(None, [run("git", "rev-parse", "--show-toplevel")])]))


def repo_slug() -> str:
    match = re.search(r"[:/]([^/:]+/[^/]+?)(?:\.git)?/?$", run("git", "remote", "get-url", "origin") or "")
    return match[1].lower() if match else ""


def inside(cwd: str, roots) -> bool:
    return any(cwd == root or cwd.startswith(root.rstrip("/") + "/") for root in roots)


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


def read_claude(path: Path, roots, slug: str, since: str, seen: set):
    """Return (session or None, its gone folders that may be ours, how many gone folders have no link to us)."""
    data = path.read_bytes()
    cwds = {json.loads(c) for c in set(CWD.findall(data))}
    ours = {c for c in cwds if inside(c, roots)}
    gone = {c for c in cwds - ours if not os.path.isdir(c)}
    if not ours and not gone:
        return None, set(), 0
    rows = list(rows_of(data))
    if any(r.get("entrypoint") == "sdk-cli" for r in rows):
        return None, set(), 0
    session = Session(path.stem)
    linked = {str(r.get("prRepository", "")).lower() for r in rows if r.get("type") == "pr-link"}
    maybe, unrelated = (gone, 0) if slug in linked else (set(), len(gone))
    if maybe and linked == {slug}:
        ours |= maybe
        maybe = set()
        session.note = "partly or fully in a removed folder, matched by its PRs"
    for row in rows:
        kind, stamp = row.get("type"), row.get("timestamp") or ""
        if kind == "ai-title":
            session.title = row.get("aiTitle") or session.title
        elif kind == "pr-link" and stamp >= since:
            session.prs[(str(row.get("prRepository", "")).lower(), row.get("prNumber"))] = None
        if kind not in ("user", "assistant") or stamp < since or row.get("cwd") not in ours or row.get("isSidechain"):
            continue
        if (uid := row.get("uuid")) in seen:
            continue
        if uid:
            seen.add(uid)
        if row.get("gitBranch"):
            session.branches[row["gitBranch"]] += 1
        content = (row.get("message") or {}).get("content")
        text = BLOCKS.sub("", text_of(content)).strip()
        if kind == "assistant":
            if text:
                session.events.append((stamp, "agent", text))
            for block in content if isinstance(content, list) else []:
                if block.get("type") == "tool_use" and block.get("name") in ("Edit", "Write", "NotebookEdit"):
                    target = block["input"].get("file_path") or block["input"].get("notebook_path") or ""
                    root = max((r for r in [*roots, *ours] if inside(target, [r])), key=len, default="")
                    # Scratch files say nothing about the repo.
                    if root and not (name := target[len(root) :].lstrip("/")).startswith(".git/"):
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
    return (session if session.events else None), maybe, unrelated


def read_codex(path: Path, roots, since: str) -> Session | None:
    with path.open("rb") as lines:
        first = next(rows_of(lines.readline()), {})
    meta = first.get("payload") or {}
    # Subagents carry a dict as source, headless runs "exec".
    if meta.get("source") == "exec" or isinstance(meta.get("source"), dict):
        return None
    session, cwd = Session(meta.get("id") or path.stem, "codex"), meta.get("cwd") or ""
    if branch := (meta.get("git") or {}).get("branch"):
        session.branches[branch] += 1
    for row in rows_of(path.read_bytes()):
        payload, stamp = row.get("payload") or {}, row.get("timestamp") or ""
        if row.get("type") == "turn_context":
            cwd = payload.get("cwd") or cwd
        kind = {"user_message": "user", "agent_message": "agent"}.get(payload.get("type"))
        if row.get("type") == "event_msg" and kind and stamp >= since and inside(cwd, roots):
            if text := BLOCKS.sub("", payload.get("message") or "").strip():
                session.events.append((stamp, kind, text))
    return session if session.events else None


def collect(since: datetime, roots, slug: str):
    """Return (sessions, newest first; {gone folder that may be ours: session ids}; other gone folders; oldest log's date)."""
    claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    codex = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "sessions"
    current, stamp = os.environ.get("CLAUDE_CODE_SESSION_ID"), since.strftime("%Y-%m-%dT%H:%M:%S")
    logs = [p for p in claude.glob("*/*.jsonl") if p.stem != current]
    sessions, maybe, unrelated, seen = [], {}, 0, set()
    for path in recent(logs, since):
        session, gone, others = read_claude(path, roots, slug, stamp, seen)
        unrelated += others
        sessions += [session] if session else []
        for folder in gone:
            maybe.setdefault(folder, []).append(path.stem)
    sessions += filter(None, (read_codex(p, roots, stamp) for p in recent(codex.rglob("*.jsonl"), since)))
    oldest = min((p.stat().st_mtime for p in logs), default=None)
    return sorted(sessions, key=lambda s: s.events[-1][0], reverse=True), maybe, unrelated, oldest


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
    out += [f"- {at[5:16]} {WHO[kind]}: {clean(text, 240)}" for at, kind, text in (e for e in human if id(e) in keep)]
    if skipped := len(human) - len(keep):
        out.append(f"  ({skipped} more user messages)")
    said = [e for e in session.events if e[1] == "agent"]
    closing = said[-1] if said else None
    if topic and (on_topic := next((e for e in reversed(said[:-1]) if topic.search(e[2])), None)):
        out.append(f"- {on_topic[0][5:16]} agent on the topic: {around(on_topic[2], topic, 400)}")
    if closing:
        out.append(f"- {closing[0][5:16]} agent's last words: {clean(closing[2], 500, tail=True)}")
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
        lines.append(f"- {at[5:16]} {WHO[kind]}: {clean(text, width, tail=kind == 'agent')}")
    kept, size = [], 0
    for line in reversed(lines):
        size += len(line)
        if size > TIMELINE_CHARS:
            kept.append(f"({len(lines) - len(kept)} earlier entries left out; narrow with --topic or --since)")
            break
        kept.append(line)
    return "\n".join([f"### {session.id} ({session.agent})  {clean(session.title, 100)}", *reversed(kept)])


def live_worktrees(roots, prs) -> list[str]:
    out, by_branch = [], {}
    for pr in reversed(prs or []):
        by_branch[pr["headRefName"]] = f"; PR #{pr['number']} {pr['state'].lower()}"
    for root in roots:
        if not os.path.isdir(root):
            continue
        status = run("git", "status", "--porcelain", cwd=root)
        if status is None:
            out.append(f"- {root}: git status failed")
            continue
        changed = [line.split(maxsplit=1)[-1] for line in status.splitlines()]
        ahead = int(run("git", "rev-list", "--count", "HEAD", "--not", "--remotes", cwd=root) or 0)
        if changed or ahead:
            branch = run("git", "branch", "--show-current", cwd=root) or "detached"
            names = f" ({', '.join(changed[:4])}{', …' if len(changed) > 4 else ''})" if changed else ""
            out.append(f"- {root} [{branch}]: {len(changed)} uncommitted{names}, {ahead} commits on no remote{by_branch.get(branch, '')}")
    return out or ["- every worktree is clean and pushed"]


def pr_line(pr: dict) -> str:
    checks = Counter((c.get("conclusion") or c.get("state") or c.get("status") or "?").lower() for c in pr["statusCheckRollup"] or [])
    state = "draft" if pr["isDraft"] and pr["state"] == "OPEN" else pr["state"].lower()
    facts = [f"updated {pr['updatedAt'][:10]}"]
    if pr["state"] == "OPEN":
        facts += [pr["mergeable"].lower(), (pr["reviewDecision"] or "no review decision").lower().replace("_", " ")]
        facts += [f"checks: {', '.join(f'{n} {k}' for k, n in checks.items()) or 'none'}"]
    return f"- #{pr['number']} {state} [{pr['headRefName']}] {clean(pr['title'], 100)} ({'; '.join(facts)})"


def fetch_prs() -> list | None:
    fields = "number,title,state,isDraft,headRefName,updatedAt,mergeable,reviewDecision,statusCheckRollup"
    raw = run("gh", "pr", "list", "--state", "all", "--limit", "100", "--json", fields)
    return None if raw is None else json.loads(raw)


def live_prs(fetched, numbers: set, topic, since: str) -> list[str]:
    if fetched is None:
        return ["- gh failed: PR state NOT checked"]
    prs = {pr["number"]: pr for pr in fetched}

    def wanted(pr):
        if pr["number"] in numbers:
            return True
        if topic:
            return bool(topic.search(f"{pr['title']} {pr['headRefName']}"))
        return pr["state"] == "OPEN" or pr["updatedAt"] >= since

    out = [pr_line(pr) for pr in prs.values() if wanted(pr)]
    if missing := sorted(numbers - prs.keys()):
        out.append(f"- not among the 100 newest, check by hand: {', '.join(f'#{n}' for n in missing)}")
    return out or ["- none"]


def main(argv=None) -> int:
    now = datetime.now(timezone.utc)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    ap.add_argument("--since", type=lambda v: epoch if v == "all" else parse_since(v, now), default="7d")
    ap.add_argument("--topic", default="", help="case-insensitive regex; join other names with |")
    ap.add_argument("--session", default="", help="a session id, or the start of one")
    ap.add_argument("--limit", type=int, default=10, help="sessions shown in full; the rest get one line")
    ap.add_argument("--no-live", action="store_true", help="skip PR and worktree state")
    args = ap.parse_args(argv)
    try:
        topic = re.compile(args.topic, re.IGNORECASE) if args.topic else None
    except re.error as e:
        ap.error(f"--topic is not a valid regex: {e}")
    roots, slug = worktrees(), repo_slug()
    if not roots:
        print("not in a git repo: run this from the repo to recall", file=sys.stderr)
        return 2

    sessions, maybe, unrelated, oldest = collect(args.since, roots, slug)
    if args.session:
        found = [s for s in sessions if s.id.startswith(args.session)]
        print("\n\n".join(timeline(s, topic) for s in found) or f"no session {args.session} from this repo in the window")
        return 0 if found else 1

    shown = [s for s in sessions if any(s.hits(topic))] if topic else sessions
    start = "all logs" if args.since == epoch else f"since {args.since:%Y-%m-%d}"
    print(f"# {slug or roots[0]}, {start} (times are UTC): {len(shown)} sessions" + (f" on the topic, of {len(sessions)}" if topic else ""))
    if oldest and oldest > args.since.timestamp():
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
            print(f"- {folder} ({len(ids)} sessions, e.g. {ids[-1]})")
        if len(maybe) > 10:
            print(f"- and {len(maybe) - 10} more")
    if unrelated:
        print(f"\n{unrelated} other gone folders were left out: nothing links their sessions to this repo")
    if not args.no_live:
        prs = fetch_prs()
        print("\n## Live now: worktrees", *live_worktrees(roots, prs), sep="\n")
        numbers = {n for s in shown if id(s) in full for repo, n in s.prs if repo == slug}
        print("\n## Live now: PRs", *live_prs(prs, numbers, topic, args.since.strftime("%Y-%m-%d")), sep="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
