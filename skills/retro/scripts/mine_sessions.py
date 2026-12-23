#!/usr/bin/env python3
"""Rank what the user keeps typing across Claude Code sessions.

Usage: mine_sessions.py [--since 30d|YYYY-MM-DD] [--root DIR] [--project TEXT] [--top N]

Counts only what a person sent: headless runs, subagents, hooks and compaction
summaries are skipped. Read-only. Likely secrets are masked in the output.
"""

import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

HUMAN_SOURCES = {"typed", "queued", "suggestion_accepted"}
BLOCKS = re.compile(r"<(system-reminder|pasted_content)\b.*?</\1>", re.DOTALL)
COMMAND = re.compile(r"<command-name>/?([^<\s]+)</command-name>")
PICK = re.compile(r"^\s*\d+\s*(?:[.,):]|$)\s*")
YES = re.compile(r"^(y|yes|ok|okay|go|go ahead|continue|do it|sure|post|push|commit|open|clean up)\b", re.IGNORECASE)
SECRET = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*"
    r"|\b(?:gh[pousr]_|github_pat_|sk-|hf_|xox[baprs]-|AKIA)[A-Za-z0-9_-]{10,}"
    r"|(?i:\b(?:password|passwd|pwd|secret|token|api[_ -]?key)\b\s*(?:[:=]|\bis\b)\s*)\S+"
    r"|://[^/\s:@]+:[^/\s@]+@",
    re.DOTALL,
)
# First match wins, so posting outranks the push that comes with it.
KINDS = [
    ("post, reply or re-request", re.compile(r"\b(post|repl(y|ies)|re-?request|approve)\b", re.IGNORECASE)),
    ("merge or mark ready", re.compile(r"\b(merge|ready)\b", re.IGNORECASE)),
    ("commit, push or PR", re.compile(r"\b(commit|push|pr|pull request)\b", re.IGNORECASE)),
    ("run, test or verify", re.compile(r"\b(re-?run|run|test|verify|check)\b", re.IGNORECASE)),
    ("fix or apply", re.compile(r"\b(fix|apply)\b", re.IGNORECASE)),
]


def parse_since(value: str, now: datetime) -> datetime:
    if m := re.fullmatch(r"(\d+)d", value):
        return now - timedelta(days=int(m[1]))
    try:
        return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        raise argparse.ArgumentTypeError(f"use Nd or YYYY-MM-DD, not {value!r}") from None


def text_of(content) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")


def is_human(row: dict) -> bool:
    if row.get("type") != "user" or row.get("entrypoint") == "sdk-cli":
        return False
    if any(row.get(k) for k in ("isSidechain", "isMeta", "isCompactSummary", "isVisibleInTranscriptOnly")):
        return False
    source, origin = row.get("promptSource"), row.get("origin")
    if source is not None:
        return source in HUMAN_SOURCES
    # Older rows have no promptSource. Keep them unless they name another origin.
    return not isinstance(origin, dict) or origin.get("kind") == "human"


def normalise(text: str) -> str:
    text = PICK.sub("", text).lower()
    text = re.sub(r"https?://\S+", "<url>", text)
    text = re.sub(r"\b(?=[0-9a-f]*\d)[0-9a-f]{7,40}\b|\d+", "N", text)
    return re.sub(r"[\s.,;:!?]+", " ", text).strip()


def redact(text: str) -> str:
    return SECRET.sub("[masked]", text)


def collect(root: Path, since: datetime, project: str):
    """Return ([(session, text)], {command: count}, unreadable line count)."""
    messages, commands, seen, bad = [], Counter(), set(), 0
    for path in sorted(root.glob("*/*.jsonl")):
        if project not in path.parent.name or path.stat().st_mtime < since.timestamp():
            continue
        with path.open(encoding="utf-8", errors="replace") as lines:
            for line in lines:
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    bad += 1
                    continue
                if not isinstance(row, dict) or not is_human(row) or row.get("timestamp", "") < since.strftime("%Y-%m-%dT%H:%M:%S"):
                    continue
                # A resumed or forked session copies earlier rows.
                uid = row.get("uuid")
                if uid in seen:
                    continue
                if uid:
                    seen.add(uid)
                text = text_of((row.get("message") or {}).get("content"))
                if names := COMMAND.findall(text):
                    commands.update(names)
                    continue
                text = BLOCKS.sub("", text).strip()
                if text and not text.startswith(("<", "[Request interrupted")):
                    messages.append((path.stem, text))
    return messages, commands, bad


def summarise(messages, commands, top: int) -> str:
    kinds, kind_sessions = Counter(), defaultdict(set)
    groups = defaultdict(list)
    picks = 0
    for session, text in messages:
        pick = bool(PICK.match(text))
        if len(text) <= 300 and (pick or (YES.match(text) and len(text) <= 80)):
            picks += 1
            body = PICK.sub("", text)
            kind = next((name for name, rx in KINDS if rx.search(body)), "bare or other")
            kinds[kind] += 1
            kind_sessions[kind].add(session)
        if len(text) <= 400 and (key := normalise(text)):
            groups[key].append((session, text))
    out = [
        f"{len(messages)} messages in {len({s for s, _ in messages})} sessions; {picks} were approvals or option picks",
        "",
        "## Approvals and picks, by what they allowed",
        *(f"{n:4}  {len(kind_sessions[k]):3} sessions  {k}" for k, n in kinds.most_common()),
        "",
        "## Repeated messages (2+ sessions)",
    ]
    repeated = [(len(v), len({s for s, _ in v}), v) for v in groups.values()]
    repeated = sorted((r for r in repeated if r[1] >= 2), key=lambda r: (-r[1], -r[0]))
    for n, sessions, rows in repeated[:top]:
        sample = " ".join(redact(rows[-1][1]).split())[:160]
        out.append(f"{n:4}  {sessions:3} sessions  {sample}  (e.g. {rows[-1][0]})")
    out += ["", "## Slash commands", *(f"{n:4}  /{c}" for c, n in commands.most_common(top))]
    return "\n".join(out)


def main(argv=None) -> int:
    now = datetime.now(timezone.utc)
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--since", type=lambda v: parse_since(v, now), default="30d")
    ap.add_argument("--root", type=Path, default=config / "projects")
    ap.add_argument("--project", default="", help="only project folders whose name contains this")
    ap.add_argument("--top", type=int, default=40)
    args = ap.parse_args(argv)
    if not args.root.is_dir():
        print(f"no session logs at {args.root}", file=sys.stderr)
        return 2
    messages, commands, bad = collect(args.root, args.since, args.project)
    if not messages and not commands:
        print("no messages in that period", file=sys.stderr)
        return 1
    print(summarise(messages, commands, args.top))
    if bad:
        print(f"\n{bad} unreadable lines skipped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
