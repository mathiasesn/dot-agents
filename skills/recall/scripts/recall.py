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
import functools
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

# Log parsing and secret masking are shared with /retro.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "retro" / "scripts"))
from mine_sessions import (  # noqa: E402
    APP_BLOCKS,
    APP_TEXT,
    BLOCKS,
    COMMAND,
    HEADLESS,
    SECRET_NAME,
    dialog_answers,
    is_human,
    parse_since,
    redact,
    text_of,
)

ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.DOTALL)
CWD = re.compile(rb'"cwd":\s*("(?:[^"\\\n]|\\.)*")')
SMALL_TALK = re.compile(r"(?!/)\W*\w{1,3}\W*")
# The app logs its own commands (/model, /diff) with the name first, and a skill's with its message first. Of its own, these ask for work.
APP_REQUEST = re.compile(r"/(?:fork|goal|plan)\s+(?!clear\b)\S")
# These skills only steer the tool, this one included: they ask for nothing and answer nothing. "/recall x, then fix it" does.
# Codex writes a skill as $recall or [$recall](its path).
STEERING = re.compile(r"(?:/|\[?\$)(?:[\w-]+:)?(?:doctor|recall|statusline)(?:\]\(\S*\))?(?!\S)(?!.*(?:[,.;:!?\n]|\b(?i:and)\b)\s*(?i:then)\b)", re.DOTALL)
# The feedback typed when dismissing a question dialog.
FEEDBACK = re.compile(r"the user said:\s*(.+?)(?:\n\nNote:.*)?$", re.DOTALL)
# How the app starts the result of a tool call the user rejected.
REJECTED = "The user doesn't want to proceed"
# The app's own words in that place, for "Chat about this" and for a message sent meanwhile: no answer yet.
NOT_FEEDBACK = ("The user wants to clarify these questions", "[From the app, not the user")
# Code, where a question mark asks nothing. A fence starts its line, and one that ends on that line is inline code.
CODE = re.compile(r"^[ \t]*(```(?![^\n]*```)|~~~).*?(?:^[ \t]*\1|\Z)|`[^`\n]+`", re.DOTALL | re.MULTILINE)
# A question mark at the end of a word, quotes and emphasis included. A URL's is not.
ASKS = re.compile(r"\?(?=[^\w\s]{0,6}(?:\s|\Z))")
# Events that only help to decide which questions are open. They are never shown.
HIDDEN = ("aside", "away", "copied", "elsewhere", "notice", "resumed", "unsure")
WHO = {"user": "USER", "answer": "ANSWER", "question": "ASKED, NOT ANSWERED", "settled": "ASKED (answered elsewhere)", "asking": "agent may be asking", "agent": "agent", "step": "agent", "summary": "SUMMARY", "pending": "SUMMARY"}
ELSEWHERE = " (the session went on elsewhere)"
ASKING_LIMIT = 3
# How Claude Code ends every summary. It only says where the log is.
SUMMARY_END = "If you need specific details from before compaction"
PENDING = re.compile(r"\b\d+\.\s*\**Pending Tasks")
TIMELINE_CHARS = 14_000
SUMMARY_CHARS = 4000
PR_LIMIT = 100
BRANCH_LIMIT = 10
# One gh call each: other people's PRs to read, and branches to look up.
LINKED_LIMIT = 30
LOOKUP_LIMIT = 30
PR_FIELDS = "number,title,state,isDraft,headRefName,headRefOid,updatedAt"
# Slow to fetch, and only worth it for open PRs.
OPEN_FIELDS = f"{PR_FIELDS},mergeable,mergeStateStatus,reviewDecision,statusCheckRollup"
# With the first two set, gh colours its JSON. A git hook sets GIT_DIR and the like, which name a repo, as GH_REPO does: the folder decides here.
UNSET = re.compile(r"CLICOLOR_FORCE|GH_FORCE_TTY|GH_REPO|GIT_(?!CONFIG_).*")
# A folder in here is a scratch one, even when it is gone.
TEMP = (tempfile.gettempdir(), "/tmp", "/private/tmp", "/var/tmp")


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
    open: list = field(default_factory=list)  # question events nothing came after, however old
    last: tuple | None = None  # the agent's last message, when nothing came after
    old: bool = False  # nothing in the window: only here for its open questions

    def earlier(self) -> list:
        """The open question dialogs from before the window."""
        return [q for q in self.open if q[1] == "question" and q not in self.events]

    def hits(self, topic) -> tuple[int, int]:
        """How many of its titles, branches, files and PRs match the topic, and how many messages."""
        about = [self.title, *self.branches, *self.files, *(f"#{n}" for _, n in self.prs)]
        said = [*self.events, *self.earlier()]
        return sum(bool(topic.search(t)) for t in about), sum(bool(topic.search(t)) for _, _, t in said)


def run(*cmd: str, cwd=None) -> str | None:
    env = {name: value for name, value in os.environ.items() if not UNSET.fullmatch(name)}
    try:
        done = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def gh(*args: str):
    """The JSON a gh command prints, or None when it failed."""
    try:
        return json.loads(run("gh", *args) or "")
    except ValueError:
        return None


def fit(text: str, width: int, tail: bool = False) -> str:
    """One printable line of text that is already masked. Masking it again would read its lines as one line of code."""
    # Half of a split emoji is valid JSON, but can't be printed.
    text = text.encode("utf-8", "replace").decode()
    text = " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", text).split())
    if len(text) <= width:
        return text
    return "…" + text[-width:] if tail else text[:width] + "…"


def clean(text: str, width: int) -> str:
    return fit(redact(text), width)


def around(text: str, topic, width: int) -> str:
    """The part of masked text around the first match."""
    match = topic.search(text)
    start = max(0, match.start() - width // 3) if match else 0
    return ("…" if start else "") + fit(text[start:], width)


def excerpt(text: str, topic, width: int, tail: bool = False) -> str:
    """The part on the topic when there is one, else the start (or end) of masked text."""
    return around(text, topic, width) if topic and topic.search(text) else fit(text, width, tail)


def worktrees() -> tuple[list[str], list[str]]:
    """Return (the checkouts, the folders of a bare repo that sessions may also run in)."""
    trees, hubs = [], []
    listed = run("git", "worktree", "list", "--porcelain")
    for block in (listed or "").split("\n\n"):
        first, *facts = block.splitlines() or [""]
        path = first.removeprefix("worktree ")
        if "bare" in facts:
            # In the hub/.bare + hub/<branch> layout, sessions run in hub. Never take in all of $HOME.
            parent = Path(path).parent
            hubs.append(str(parent) if Path(path).name in (".bare", ".git") and parent != Path.home() else path)
        # In a submodule, git lists its folder in .git here. The next line adds the real one.
        elif path and run("git", "rev-parse", "--is-inside-work-tree", cwd=path) != "false":
            trees.append(path)
    trees += filter(None, [run("git", "rev-parse", "--show-toplevel")])
    if listed is None and trees:
        print("other worktrees NOT checked, nor the sessions in them: git worktree list failed")
    return list(dict.fromkeys(trees)), hubs


def slug_of(url: str) -> str:
    url = re.sub(r"://[^/]*@", "://", url)  # a login, which can hold a token
    match = re.search(r"[:/]([^/:]+/[^/]+?)(?:\.git)?/?$", url)
    return match[1].lower() if match else ""


def repo_slugs() -> list[str]:
    """owner/name of every remote, origin first: in a fork, the PRs belong to another remote."""
    remotes = sorted((run("git", "remote") or "").split(), key=lambda name: name != "origin")
    slugs = [slug_of(run("git", "remote", "get-url", name) or "") for name in remotes]
    return list(dict.fromkeys(filter(None, slugs)))


def many(count: int, one: str, more: str = "") -> str:
    return f"{count} {one if count == 1 else more or one + 's'}"


@functools.lru_cache(maxsize=None)
def in_no_repo(folder: str) -> bool:
    """True for a folder such as a scratch one, also after a cleanup. What a session of this repo says there is still about this repo.

    git can't tell: it also fails next to a .bare repo, and in a worktree whose repo has moved. An empty .git is no repo.
    """
    if not os.path.isdir(folder):
        return inside(folder, TEMP)
    above = [Path(folder), *Path(folder).parents]
    return not any((p / ".git").is_file() or any((p / name / "HEAD").is_file() for name in (".git", ".bare", "")) for p in above)


def inside(cwd: str, roots) -> bool:
    return any(cwd == root or cwd.startswith(root.rstrip("/") + "/") for root in roots)


@functools.lru_cache(maxsize=None)
def ever_tracked() -> set[str]:
    """Every file and folder that any commit has, deleted since or not."""
    listed = run("git", "-c", "core.quotePath=false", "log", "--all", "--format=", "--name-only", "--no-relative")
    if listed is None:
        print("files edited in removed folders NOT checked, so some are missing or have a long path: git log failed")
    files = (listed or "").splitlines()
    return {*files, *(str(folder) for file in set(files) for folder in Path(file).parents)}


@functools.lru_cache(maxsize=None)
def is_checkout(root: str) -> bool:
    """False for the folder of a bare repo, which holds nothing but worktrees."""
    return run("git", "rev-parse", "--is-inside-work-tree", cwd=root) == "true"


def repo_path(target: str, roots, folders=()) -> str:
    """target relative to its checkout, or "" for files outside the repo (scratch files) and in .git."""
    root = max((r for r in roots if inside(target, [r])), key=len, default="")
    # A session folder can be a subfolder of its checkout, so those only count when the checkout is gone.
    gone = min((f for f in folders if inside(target, [f]) and len(f) > len(root) and not os.path.isdir(f)), key=len, default="")
    # Next to the checkout, app-fix is a worktree of app, wherever the session ran.
    beside = next((r + target[len(r) :].split("/")[0] for r in roots if target.startswith(r)), "")
    gone = beside if beside and not os.path.isdir(beside) else gone
    if not root and not gone:
        return ""
    base = root if root and is_checkout(root) else gone or root
    name = target[len(base) :].lstrip("/") if base else ""
    if name.startswith(".git/"):
        return ""
    folder = os.path.dirname(name)
    if os.path.isdir(os.path.dirname(target)) or (folder and folder in ever_tracked()):
        return name
    # In a removed worktree or a scratch folder. A folder and file that git knows are the repo's, wherever they were.
    parts = target.split("/")
    for start in range(1, len(parts) - 1):
        if (tail := "/".join(parts[start:])) in ever_tracked():
            return tail
    # Where the session ran, a new file or one at the top counts too.
    own = target[len(gone) + 1 :] if gone else ""
    if own and own.split("/")[0] in ever_tracked():
        return own
    return name if root else ""


def message_text(content) -> str:
    """What a message says, without pasted text and reminders. A message of only a paste or an image still says something."""
    raw = text_of(content)
    image = isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "image" for b in content)
    return BLOCKS.sub("", raw).strip() or ("[attachment]" if image or "<pasted_content" in raw else "")


def typed_answer(question: str, answer: str) -> str:
    # Masking goes by the label before a value. Here that is the question, so an answer that looks like a password is masked.
    secret = re.search(SECRET_NAME, question, re.IGNORECASE) and re.fullmatch(r"(?=\S*\d)(?=\S*[A-Za-z])\S{8,}", answer)
    return "[masked]" if secret else answer


def human_events(row: dict, text: str, tools: dict):
    """Yield (kind, text) for what the user said in a row: dialog answers, why they rejected a tool call, and a message.

    tools: {tool call id: tool name}
    """
    result = row.get("toolUseResult") if isinstance(row.get("toolUseResult"), dict) else {}
    asked, remarks = result.get("questions") or [], result.get("annotations") or {}
    offered = {o.get("label") for q in asked if isinstance(q, dict) for o in q.get("options") or [] if isinstance(o, dict)}
    for question, label in dialog_answers(row):
        # An option of the dialog is no secret.
        label = label if label in offered else typed_answer(question, label)
        note = (remarks.get(question) or {}).get("notes")
        yield "answer", f"{question} → {label}" + (f" ({typed_answer(question, note)})" if note else "")
    for call, (failed, said) in dialog_results([row]).items():
        why = FEEDBACK.search(said) if failed and said.startswith(REJECTED) else None
        # A dialog's comes with its question, from dialog_events.
        if why and not why[1].startswith(NOT_FEEDBACK) and tools.get(call) != "AskUserQuestion":
            yield "rejected", f"(rejected {tools.get(call, 'a tool call')}) {why[1]}"
    if command := COMMAND.match(text):
        args = ARGS.search(text)
        named_first = text.lstrip().startswith("<command-name>")
        text = f"/{command[1]} {args[1] if args else ''}".strip()
        if named_first and not APP_REQUEST.match(text):
            return
    else:
        text = APP_BLOCKS.sub("", text)
    if text and not APP_TEXT.match(text):
        yield "aside" if STEERING.match(text) else "user", text


def queued_message(row: dict) -> str:
    """What the user typed while the agent was working: logged as an attachment, often only there."""
    note = row.get("attachment")
    if not isinstance(note, dict) or note.get("type") != "queued_command" or note.get("commandMode") != "prompt":
        return ""
    origin = note.get("origin")
    return message_text(note.get("prompt")) if isinstance(origin, dict) and origin.get("kind") == "human" else ""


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
    asked = [q.get("question") or "" for q in (block.get("input") or {}).get("questions") or [] if isinstance(q, dict)]
    feedback = FEEDBACK.search(said)
    if feedback and not feedback[1].startswith(NOT_FEEDBACK):
        yield "answer", f"{' / '.join(asked)} → {typed_answer(' / '.join(asked), feedback[1])}"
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


def last_reply(events) -> int:
    """The index of the last thing the user said that can settle a question, or -1."""
    return max((i for i, e in enumerate(events) if e[1] in ("user", "answer", "elsewhere")), default=-1)


def last_words(events):
    """The agent's last event, when the user said nothing after it, nor the agent in another folder. None otherwise."""
    last = next((e for e in reversed(events[last_reply(events) + 1 :]) if e[1] in ("agent", "away")), None)
    return last if last and last[1] == "agent" else None


def with_steps(events) -> list:
    """Mark what the agent says on the way as "step": its last message of a turn says what came of it.

    Done while the events that end a turn, such as a finished background task, are still there.
    """
    return [(e[0], "step", *e[2:]) if [e[1], *(n[1] for n in events[i + 1 : i + 2])] == ["agent", "agent"] else e for i, e in enumerate(events)]


def without_asides(events) -> list:
    """Leave out the answers to /recall: they are about other work, and what the agent said before still stands."""
    aside, kept = False, []
    for event in events:
        if event[1] == "edited":
            # "/recall x, then fix it": from the first edit on, it is work the user asked for.
            if aside:
                asked = max(i for i, e in enumerate(kept) if e[1] == "aside")
                kept[asked] = (kept[asked][0], "user", *kept[asked][2:])
            aside = False
            continue
        if event[1] == "rejected":
            # Turning down a command that /recall wants to run is no new request.
            if aside:
                continue
            event = (event[0], "user", *event[2:])
        if event[1] in ("aside", "user", "answer", "elsewhere", "notice"):
            aside = event[1] == "aside"
        if not (aside and event[1] in ("agent", "away")):
            kept.append(event)
    return kept


def read_claude(path: Path, roots, slugs: set, since: str, seen: dict, settled: dict, asked: str = "", old: bool = False):
    """Return (session or None, its gone folders that may be ours, its gone folders with no link to us).

    asked: the --session id. Naming a session opens it even when its gone folder may not be ours.
    seen: {row id: the session it was read from}. A fork or resume copies rows, and only the first log keeps them.
    settled: {row id of a question: the session it was answered in}, which can be a fork of the one that asked.
    old: last written before the window, so only its open questions matter, and folders that have one.
    """
    data = path.read_bytes()
    if old and b"AskUserQuestion" not in data:
        return None, set(), set()
    cwds = set()
    for raw in set(CWD.findall(data)):
        with contextlib.suppress(ValueError):  # a damaged line
            cwds.add(json.loads(raw))
    if not any(inside(c, roots) or not os.path.isdir(c) for c in cwds):
        return None, set(), set()
    # An attended session can have headless rows too (claude -p --continue).
    rows = [r for r in rows_of(data) if r.get("entrypoint") not in HEADLESS]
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
    # Only when it began in the repo: one that began in the home folder can be about anything.
    began = next((r["cwd"] for r in rows if isinstance(r.get("cwd"), str)), "")
    scratch = {c for c in cwds - ours if in_no_repo(c)} if began in ours else set()
    if linked:
        # To another repo too, or its gone folders were ours above. One that was on a branch can be a clone of that repo. Without a repo, the branch is "HEAD" or empty.
        scratch -= {c for r in rows if r.get("gitBranch") not in (None, "", "HEAD") and isinstance(c := r.get("cwd"), str) and c in gone}
    maybe, unrelated = maybe - scratch, unrelated - scratch
    results, queued, sent, custom, shared = dialog_results(rows), [], [], "", Counter()
    calls = (b for r in rows if r.get("type") == "assistant" and isinstance(c := (r.get("message") or {}).get("content"), list) for b in c)
    tools = {b.get("id"): b.get("name") for b in calls if isinstance(b, dict) and b.get("type") == "tool_use"}
    # Every event of the log, as (timestamp, kind, text, row id): what settles a question can be on either side of since.
    events, before = [], Session(path.stem)
    for row in rows:
        kind, stamp = row.get("type"), row.get("timestamp") or ""
        if kind == "ai-title":
            session.title = row.get("aiTitle") or session.title
        elif kind == "custom-title":
            custom = row.get("customTitle") or custom
        elif kind == "pr-link":
            (session if stamp >= since else before).prs[(str(row.get("prRepository", "")).lower(), row.get("prNumber"))] = None
        # A finished task, another agent's message or a scheduled wakeup starts a new turn. One that arrives during a turn
        # is an attachment, and what follows can still be the brief. Older rows name only their origin.
        began = ((row.get("origin") or {}).get("kind") or row.get("turnOrigin") or "human").replace("_", "-")
        if kind == "user" and began != "human" and not row.get("isCompactSummary"):
            # After a notice, the agent speaks of its own work again. Once a blocked command is approved, it goes on with what it was
            # doing. Only that has this origin: a CI event shares its turnOrigin.
            events.append((stamp, "resumed" if (row.get("origin") or {}).get("kind") == "auto-continuation" else "notice", "", None))
        typed = queued_message(row) if kind == "attachment" else ""
        if not (typed or kind in ("user", "assistant")) or row.get("isSidechain"):
            continue
        message = row.get("message") or {}
        if message.get("model") == "<synthetic>" and not row.get("isVirtual"):
            continue  # The app's own notice, such as a usage limit. The virtual ones are tool calls made in code.
        content = message.get("content")
        text = typed or message_text(content)
        if (cwd := row.get("cwd")) not in ours | scratch:
            # Work done elsewhere is not shown, but a reply typed there still answers.
            if typed or is_human(row):
                events += ((stamp, what if what == "aside" else "elsewhere", said, None) for what, said in human_events(row, text, tools))
            if kind == "assistant" and text:
                events.append((stamp, "away", "", None))
            for block in content if kind == "assistant" and isinstance(content, list) else []:
                if block.get("name") == "AskUserQuestion" and any(what == "question" for what, _ in dialog_events(block, results)):
                    events.append((stamp, "unsure", cwd, None))
            continue
        if (uid := row.get("uuid")) in seen:
            if stamp >= since:
                shared[seen[uid]] += 1
            if kind == "assistant" and text:
                events.append((stamp, "copied", "", uid))
            for block in content if kind == "assistant" and isinstance(content, list) else []:
                if block.get("name") == "AskUserQuestion":
                    events.append((stamp, "copied", "", uid))
                    if not any(what == "question" for what, _ in dialog_events(block, results)):
                        settled.setdefault(uid, session.id)
            continue
        if uid:
            seen[uid] = session.id
        part = session if stamp >= since else before
        if row.get("gitBranch") not in (None, "", "HEAD"):
            part.branches[row["gitBranch"]] += 1
        if typed:
            queued += ((stamp, what, said) for what, said in human_events(row, text, tools))
        elif kind == "assistant":
            if text:
                events.append((stamp, "agent", text, uid))
            for block in content if isinstance(content, list) else []:
                if block.get("type") != "tool_use":
                    continue
                if block.get("name") == "AskUserQuestion":
                    asked_here = [(stamp, what, said, uid) for what, said in dialog_events(block, results)]
                    events += asked_here
                    if uid and not any(e[1] == "question" for e in asked_here):
                        settled.setdefault(uid, session.id)  # answered in the dialog: a copy of it may still look open
                elif block.get("name") in ("Edit", "Write", "NotebookEdit") and not results.get(block.get("id"), (False, ""))[0]:
                    where = block.get("input") or {}
                    target = where.get("file_path") or where.get("notebook_path") or ""
                    if name := repo_path(target, roots, ours):
                        part.files[name] += 1
                        events.append((stamp, "edited", "", None))
        elif row.get("isCompactSummary"):
            events.append((stamp, "summary", text.rsplit(SUMMARY_END, 1)[0], uid))
        elif is_human(row):
            for what, said in human_events(row, text, tools):
                events.append((stamp, what, said, uid))
                if what == "user" and row.get("promptSource") != "typed":
                    sent.append((stamp, said))
    # A queued message can be logged a second time, as a normal message once it is delivered. The same words
    # sent earlier, or typed again later, are another message.
    for event in sorted(queued):
        if copy := next((s for s in sent if s[1] == event[2] and s[0] >= event[0]), None):
            sent.remove(copy)
        elif event[2]:
            events.append((*event, None))
    events.sort(key=lambda e: e[0])
    events = without_asides(events)
    replied = last_reply(events)
    session.open = [e for e in events[replied + 1 :] if e[1] == "question"]
    session.last = last_words(events)
    for _, kind, _, uid in events[: max(replied, 0)]:
        if uid and kind in ("question", "copied", "agent"):
            settled.setdefault(uid, session.id)
    if old:
        waiting = {e[2] for e in events[replied + 1 :] if e[1] == "unsure"}
        maybe, unrelated = maybe & waiting, unrelated & waiting
    # When a background task ends, the agent's next message can bury a question.
    # What the agent asked before it went on in another folder is settled.
    moved = max((i for i, e in enumerate(events) if e[1] == "away"), default=-1)
    said = [e for e in events[max(replied, moved) + 1 :] if e[1] in ("agent", "notice", "resumed")]
    buried = [e for e, after in ((e, said[i + 1]) for i, e in enumerate(said[:-1])) if after[1] != "agent" and e is not session.last and e[0] >= since and asks(e[2]) and asks(redact(e[2]))]
    session.open += [(at, "asking", text, uid) for at, _, text, uid in buried]
    everything = [e[:3] for e in with_steps(events) if e[1] not in HIDDEN]
    session.events = [e for e in everything if e[0] >= since]
    if not session.events and session.open:
        session.old, session.events = True, everything
        session.branches, session.files, session.prs = before.branches, before.files, before.prs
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
    began = inside(cwd, roots) or (linked and not os.path.isdir(cwd))
    if branch := git.get("branch"):
        session.branches[branch] += 1
    for row in rows_of(path.read_bytes()):
        payload, stamp = row.get("payload") or {}, row.get("timestamp") or ""
        if row.get("type") == "turn_context":
            cwd = payload.get("cwd") or cwd
        if row.get("type") != "event_msg" or stamp < since:
            continue
        ours = inside(cwd, roots)
        if not ours and began and in_no_repo(cwd):
            ours = True
        if not ours and cwd and not os.path.isdir(cwd):
            if linked:
                ours, session.note = True, "partly or fully in a removed folder, matched by its remote"
            else:
                unrelated.add(cwd)
        kind = {"user_message": "user", "agent_message": "agent"}.get(payload.get("type"))
        text = BLOCKS.sub("", payload.get("message") or "").strip() if kind else ""
        if kind == "user" and not text and (payload.get("images") or payload.get("local_images")):
            text = "[attachment]"
        if kind == "user" and STEERING.match(text):
            kind = "aside"
        if not ours:
            # Work done elsewhere is not shown, but a reply typed there still answers.
            if text:
                session.events.append((stamp, {"user": "elsewhere", "agent": "away"}.get(kind, kind), "" if kind == "agent" else text))
            continue
        if text:
            session.events.append((stamp, kind, text))
        elif payload.get("type") == "patch_apply_end" and payload.get("success"):
            names = (repo_path(os.path.join(cwd, target), roots, [cwd]) for target in payload.get("changes") or {})
            if edited := list(filter(None, names)):
                session.files.update(edited)
                session.events.append((stamp, "edited", ""))
    session.events = without_asides(session.events)
    if last := last_words(session.events):
        session.last = (*last, None)
    session.events = [e for e in with_steps(session.events) if e[1] not in HIDDEN]
    return (session if session.events else None), unrelated


def collect(since: datetime, roots, slugs: set, asked: str = ""):
    """Return (sessions, newest first; {gone folder that may be ours: session ids}; other gone folders; oldest log's date; unread logs)."""
    claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    codex = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "sessions"
    current, stamp = os.environ.get("CLAUDE_CODE_SESSION_ID"), since.strftime("%Y-%m-%dT%H:%M:%S")
    logs, unread = dated(p for p in claude.glob("*/*.jsonl") if p.stem != current)
    codex_logs, codex_unread = dated(codex.rglob("*.jsonl"))
    unread += codex_unread
    sessions, maybe, unrelated, seen, settled = [], {}, set(), {}, {}
    # Oldest first, so a resumed copy only adds its new rows. A session asked for by id is shown whole.
    # This session is not shown, but it can be a fork in which the user just answered.
    for path in claude.glob(f"*/{current}.jsonl") if current else []:
        try:
            read_claude(path, roots, slugs, stamp, {}, settled)
        except OSError:
            unread.append(path)
    # Logs from before the window too: a question in them can still be open.
    for modified, path in logs:
        old = modified < since.timestamp()
        try:
            session, gone, others = read_claude(path, roots, slugs, stamp, {} if asked and path.stem.startswith(asked) else seen, settled, asked, old)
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
    for session in sessions:
        elsewhere = {settled[e[3]]: None for e in session.open if e[3] in settled}
        if elsewhere:
            session.note = "; ".join(filter(None, [session.note, f"a question left open here was answered in {', '.join(elsewhere)}"]))
        done = [e[:3] for e in session.open if e[3] in settled]
        session.events = [(e[0], "settled", e[2]) if e[1] == "question" and e in done else e for e in session.events]
        session.open = [e[:3] for e in session.open if e[3] not in settled]
        if session.last and session.last[3] in settled:
            session.last = None
        # One line each, so a topic of several words also matches across line breaks. Masked first: a secret can span lines.
        session.title = " ".join(redact(session.title).split())
        session.events = [(at, kind, " ".join(redact(text).split())) for at, kind, text in session.events]
        session.open = [(at, kind, " ".join((asks if kind == "asking" else str)(redact(text)).split())) for at, kind, text in session.open]
    sessions = [s for s in sessions if s.open or not s.old]
    oldest = logs[0][0] if logs else None
    return sorted(sessions, key=lambda s: s.events[-1][0], reverse=True), maybe, unrelated - maybe.keys(), oldest, unread


def pr_names(session: Session, slug: str) -> str:
    return ", ".join(f"#{n}" if repo == slug else f"{repo}#{n}" for repo, n in session.prs)


def open_questions(session: Session) -> list[str]:
    """The question dialogs nothing came after, and questions buried by a finished background task: the user has the next move."""
    asking = [e for e in session.open if e[1] == "asking"]
    # A scheduled wakeup can bury the same question again and again.
    left = asking[:-ASKING_LIMIT]
    lines = [f"- {at[5:16]} {WHO[kind]}: {fit(text, 500 if kind == 'asking' else 240)}" for at, kind, text in session.open if (at, kind, text) not in left]
    return lines + [f"  ({many(len(left), 'earlier message')} that may ask something: --session {session.id})"] * bool(left)


def may_ask(session: Session, after: int = 0) -> str:
    """What the agent's last message may be asking, or "" when the user replied."""
    return asks(redact(session.last[2]), after) if session.last else ""


def asks(text: str, after: int = 0) -> str:
    """The text around its last question mark, or "" without one, or when under `after` characters follow it.

    Whether that still waits on the user is for the reader to judge: text alone does not tell a question from one the agent answered itself.
    """
    # Without its code, but with every character in the same place.
    marks = [m.start() for m in ASKS.finditer(CODE.sub(lambda m: "x" * len(m[0]), text))]
    if not marks or len(" ".join(text[marks[-1] :].split())) < after:
        return ""
    start = max(0, marks[-1] - 240)
    return ("…" if start else "") + fit(text[start:], 480)


def replied_elsewhere(session: Session) -> int:
    """The index of the agent's last event when the user replied to it in a fork or from another folder, so not in these events. Else -1."""
    spoke = max((i for i, e in enumerate(session.events) if e[1] == "agent"), default=-1)
    return -1 if session.last or last_reply(session.events[spoke + 1 :]) >= 0 else spoke


def request(session: Session) -> str:
    """The first thing the user asked for."""
    return next((e[2] for e in session.events if e[1] in ("user", "answer") and not SMALL_TALK.fullmatch(e[2])), "")


def title_line(session: Session, slug: str) -> str:
    # Codex gives its sessions no title.
    head = f"- {session.id} {session.events[-1][0][:10]} {fit(session.title or request(session), 100)} {pr_names(session, slug)}".rstrip()
    asked = open_questions(session)
    # What it says before a question dialog leads up to that.
    if not any(e[1] == "question" and e[0] >= session.last[0] for e in session.open if session.last) and (words := may_ask(session)):
        asked += [f"- {session.last[0][5:16]} agent may be asking: {words}"]
    return "\n".join([head, *(f"  {line}" for line in asked)])


def digest(session: Session, topic, slug: str) -> str:
    human = [e for e in session.events if e[1] in ("user", "answer") and not SMALL_TALK.fullmatch(e[2])]
    # What it set out to do, what it says on the topic, and the last word.
    matching = [e for e in human if topic and topic.search(e[2])]
    keep = {id(e) for e in human[:1] + matching[-5:] + human[-3:]}
    first, last = session.events[0][0], session.events[-1][0]
    head = f"### {session.id} ({session.agent}) {first[:16]} → {last[:16]}  {fit(session.title, 100)}"
    facts = [
        ("branches", ", ".join(b for b, _ in session.branches.most_common(4))),
        ("PRs", pr_names(session, slug)),
        ("edited", ", ".join(f for f, _ in session.files.most_common(6))),
        ("topic", "{} titles/branches/files/PRs, {}".format(session.hits(topic)[0], many(session.hits(topic)[1], "message")) if topic else ""),
        ("note", session.note),
    ]
    out = [head, *(f"{name}: {clean(value, 300)}" for name, value in facts if value)]
    out += [f"- {at[5:16]} {WHO[kind]}: {excerpt(text, topic, 240)}" for at, kind, text in (e for e in human if id(e) in keep)]
    if skipped := len(human) - len(keep):
        out.append(f"  ({many(skipped, 'more user message')})")
    said = [e for e in session.events if e[1] in ("agent", "step", "summary")]
    closing = next((e for e in reversed(said) if e[1] == "agent"), None)
    # The last words are shown below, but only their end.
    unseen = [e for e in said if topic and topic.search(e[2]) and not (e is closing and topic.search(fit(e[2], 500, tail=True)))]
    if unseen:
        at, kind, text = unseen[-1]
        out.append(f"- {at[5:16]} {'summary' if kind == 'summary' else 'agent'} on the topic: {around(text, topic, 400)}")
    spoke = max((i for i, e in enumerate(session.events) if e[1] == "agent"), default=-1)
    after = session.events[spoke + 1 :]
    if closing:
        elsewhere = ELSEWHERE if replied_elsewhere(session) >= 0 else ""
        out.append(f"- {closing[0][5:16]} agent's last words{elsewhere}: {fit(closing[2], 500, tail=True)}")
        # Long options after a question push it out of those words.
        if question := may_ask(session, after=400):
            out.append(f"- {closing[0][5:16]} agent may be asking: {question}")
    # A short reply ("no") to those last words.
    for at, kind, text in after:
        if kind in ("user", "answer") and SMALL_TALK.fullmatch(text):
            out.append(f"- {at[5:16]} {WHO[kind]} (after that): {fit(text, 240)}")
    return "\n".join(out + open_questions(session))


def timeline(session: Session, topic) -> str:
    # A question from before the window is shown too, as in the digest.
    lines, shown, turn = [], {}, 0
    for event in [*session.earlier(), *session.events]:
        # Of what the agent says in a turn, only the last message is shown: with a topic, the last one on it.
        if not topic or topic.search(event[2]):
            shown[turn] = event
        turn += event[1] != "step"
    answered = replied_elsewhere(session)
    for event in shown.values():
        at, kind, text = event
        # On a topic, these are cut around it: short, to leave room for what the user said.
        widths = {"summary": 300, "agent": 300, "step": 300} if topic else {"summary": SUMMARY_CHARS, "agent": 700}
        width = widths.get(kind, 500)
        # A compaction summary ends with what was left to do. The start repeats messages the log has.
        if kind == "summary" and not topic and (pending := [m.start() for m in PENDING.finditer(text)]):
            text, kind = text[pending[-1] :], "pending"
        elsewhere = ELSEWHERE if answered >= 0 and event is session.events[answered] else ""
        lines.append(f"- {at[5:16]} {WHO[kind]}{elsewhere}: {excerpt(text, topic, width, tail=kind in ('agent', 'summary'))}")
        # The digest names this command for the questions it leaves out, so one too far from the end to be seen gets its own line.
        for asked, what, words in session.open:
            if (asked, what) == (at, "asking") and words.strip("…") in text and words.strip("…") not in lines[-1]:
                lines[-1] += f"\n- {at[5:16]} {WHO['asking']}: {words}"
    # What fits: where the agent stopped, then what the user said, then the rest, each from the newest back.
    kinds = [event[1] for event in shown.values()]
    stopped = max((i for i, kind in enumerate(kinds) if kind == "agent"), default=-1)
    theirs = {i for i, kind in enumerate(kinds) if kind in ("user", "answer", "question")}
    kept, size = set(), 0
    for i in sorted(range(len(lines)), key=lambda i: (i != stopped, i not in theirs, -i)):
        size += len(lines[i])
        if size > TIMELINE_CHARS:
            break
        kept.add(i)
    head = [f"### {session.id} ({session.agent})  {fit(session.title, 100)}", *([f"note: {session.note}"] if session.note else [])]
    if topic and not lines:
        head.append("no entries match --topic")
    if left := len(lines) - len(kept):
        head.append(f"({many(left, 'entry', 'entries')} left out, {len(theirs - kept)} of them the user's; {'use a narrower' if topic else 'narrow with'} --topic)")
    return "\n".join([*head, *(lines[i] for i in sorted(kept))])


def unpushed(ref: str, branch: str, heads: set, lookups: list, cwd=None) -> tuple[int | None, bool]:
    """Return (how many commits of ref are on no remote and in no PR, whether its PRs could be looked up).

    A PR keeps its commits after its branch is deleted. The count is None when git failed.
    heads: the last commit of every PR already read. lookups: one item per branch that may still be looked up on GitHub.
    """

    def missing(*held):
        listed = run("git", "rev-list", ref, "--not", "--remotes", *held, cwd=cwd)
        return None if listed is None else listed.split()

    commits = missing()
    if commits is None:
        # A new repo's branch has no commits yet.
        name = run("git", "symbolic-ref", "-q", "HEAD", cwd=cwd) if ref == "HEAD" else None
        return (0 if name and run("git", "for-each-ref", name, cwd=cwd) == "" else None), True
    known, listed = [c for c in commits if c in heads], set()
    if known:
        commits = missing(*known)
    allowed = bool(commits and lookups and lookups.pop())
    # By branch: an older PR, or an earlier one from a branch name used twice. By the oldest commit: a PR
    # checked out without a branch or under another name. The commits API would miss PRs from forks.
    # Each PR costs a point of GitHub's hourly 5,000.
    for option in ("--head", "--search"):
        value = branch if option == "--head" else (commits or [""])[-1]
        if not commits or not value:
            continue
        prs = gh("pr", "list", option, value, "--state", "all", "--limit", "5", "--json", "headRefOid,commits") if allowed else None
        if prs is None:
            lookups.clear()  # after one failure, don't wait for the next
            return len(commits), False
        listed |= {c["oid"] for pr in prs for c in pr["commits"]}
        if held := [c for c in commits if c in {pr["headRefOid"] for pr in prs}]:
            known += held
            commits = missing(*known)
        commits = commits and [c for c in commits if c not in listed]
    return None if commits is None else len(commits), True


def rebasing(tree: str) -> str:
    """The branch a checkout is in the middle of rebasing. Git calls it detached until that is done."""
    for state in ("rebase-merge", "rebase-apply"):
        path = run("git", "rev-parse", "--git-path", f"{state}/head-name", cwd=tree)
        with contextlib.suppress(OSError):
            name = Path(tree, path or "").read_text(encoding="utf-8").strip()
            if name.startswith("refs/heads/"):
                return name.removeprefix("refs/heads/")
    return ""


def pr_state(pr: dict) -> str:
    return "draft" if pr["isDraft"] and pr["state"] == "OPEN" else pr["state"].lower()


def live_worktrees(trees, prs) -> list[str]:
    # Only the user's own PRs: anyone's fork can have a branch with the same name.
    by_branch = {pr["headRefName"]: pr for pr in reversed(prs or []) if "author" not in pr}

    heads = {pr["headRefOid"] for pr in prs or []}
    lookups = [True] * (LOOKUP_LIMIT if prs is not None else 0)

    def facts(branch, ahead, looked):
        pr = by_branch.get(branch)
        count = "unpushed commits NOT checked" if ahead is None else f"{many(ahead, 'commit')} on no remote"
        count += "" if looked else " (they may be in a PR: NOT checked on GitHub)"
        return count, f"; PR #{pr['number']} {pr_state(pr)}" if pr else ""

    out, checked, loose = [], set(), 0
    for tree in trees:
        if not os.path.isdir(tree):
            continue
        branch = run("git", "branch", "--show-current", cwd=tree) or ""
        moving = "" if branch else rebasing(tree)
        branch = branch or moving
        checked.add(branch)
        # Without its optional lock, git status never gets in the way of an agent committing there.
        # A worktree inside this one is not its work, though git lists it as untracked.
        nested = [f":(top,exclude,literal){os.path.relpath(other, tree)}" for other in trees if other != tree and inside(other, [tree])]
        status = run("git", "--no-optional-locks", "-c", "core.quotePath=false", "status", "--porcelain", "--untracked-files=normal", "--", ":/", *nested, cwd=tree)
        if status is None:
            out.append(f"- {redact(tree)}: git status failed, uncommitted and unpushed work NOT checked")
            continue
        changed = [redact(line.split(maxsplit=1)[-1]) for line in status.splitlines()]
        # In a rebase, the branch still has every commit. HEAD has only those done so far.
        ahead, looked = unpushed(f"refs/heads/{moving}" if moving else "HEAD", branch, heads, lookups, tree)
        if changed or moving or ahead != 0:
            names = f" ({', '.join(changed[:4])}{', …' if len(changed) > 4 else ''})" if changed else ""
            count, label = facts(branch, ahead, looked)
            out.append(f"- {redact(tree)} [{redact(branch) or 'detached'}{', rebase in progress' if moving else ''}]: {len(changed)} uncommitted{names}, {count}{label}")
    refs = run("git", "for-each-ref", "--sort=-committerdate", "--format=%(refname:lstrip=2)%09%(committerdate:short)", "refs/heads")
    if refs is None:
        out.append("- branches without a worktree: unpushed commits NOT checked, git for-each-ref failed")
    for branch, _, date in (line.partition("\t") for line in (refs or "").splitlines()):
        if branch in checked:
            continue
        ahead, looked = unpushed(f"refs/heads/{branch}", branch, heads, lookups)
        if ahead == 0:
            continue
        if loose == BRANCH_LIMIT:
            out.append("- older branches have commits on no remote too: git log --branches --not --remotes")
            break
        loose += 1
        count, label = facts(branch, ahead, looked)
        out.append(f"- branch {redact(branch)}, not checked out: {count}, last one {date}{label}")
    # Every worktree shares one stash. A bare repo without worktrees can't list it.
    if home := next(filter(os.path.isdir, trees), None):
        stashed = run("git", "stash", "list", "--format=%cs", cwd=home)
        if stashed is None:
            out.append("- stashed work NOT checked, git stash list failed")
        elif stashed:
            out.append(f"- {many(len(stashed.split()), 'stash entry', 'stash entries')}, on no branch, the newest from {stashed.split()[0]}: git stash list")
    return out or ["- every worktree and branch is clean and pushed"]


def pr_line(pr: dict) -> str:
    checks = Counter((c.get("conclusion") or c.get("state") or c.get("status") or "?").lower() for c in pr.get("statusCheckRollup") or [])
    facts = [f"updated {pr['updatedAt'][:10]}"]
    if author := (pr.get("author") or {}).get("login"):
        facts.insert(0, f"by {author}")
    if pr["state"] == "OPEN" and "mergeable" in pr:
        # GitHub can refuse a merge without conflicts: behind its base, or blocked by a rule.
        state = (pr.get("mergeStateStatus") or "").lower()
        facts += [pr["mergeable"].lower() + (f" but {state}" if state in ("behind", "blocked") else ""), (pr["reviewDecision"] or "no review decision").lower().replace("_", " ")]
        facts += [f"checks: {', '.join(f'{n} {k}' for k, n in checks.items()) or 'none'}"]
    return f"- #{pr['number']} {pr_state(pr)} [{redact(pr['headRefName'])}] {clean(pr['title'], 100)} ({'; '.join(facts)})"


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


def live_prs(fetched, numbers: set, topic, since: str, elsewhere=(), about=()) -> list[str]:
    """elsewhere: the names of linked PRs in other repos, which are not read. about: numbers known to be on the topic."""
    if fetched is None:
        return ["- gh failed: PR state NOT checked"]

    def wanted(pr):
        if topic:
            return pr["number"] in about or bool(topic.search(f"#{pr['number']} {pr['title']} {pr['headRefName']}"))
        return pr["number"] in numbers or pr["state"] == "OPEN" or pr["updatedAt"] >= since

    out = [pr_line(pr) for pr in fetched if wanted(pr)] or ["- none"]
    if off := sorted(pr["number"] for pr in fetched if (pr["number"] in numbers or pr["state"] == "OPEN") and not wanted(pr)):
        out.append(f"- your open ones and those these sessions linked, without the topic in their title or branch: {', '.join(f'#{n}' for n in off)}")
    if missing := [*(f"#{n}" for n in sorted(numbers - {pr["number"] for pr in fetched})), *sorted(elsewhere)]:
        out.append(f"- not read, check by hand: {', '.join(missing)}")
    if sum("author" not in pr for pr in fetched) >= PR_LIMIT:
        out.append(f"- only your {PR_LIMIT} newest PRs and your {PR_LIMIT} newest open ones were read; search older ones with gh pr list --search")
    return out


def natural(value: str) -> int:
    if (number := int(value)) < 0:
        raise ValueError(value)
    return number


def main(argv=None) -> int:
    now = datetime.now(timezone.utc)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)

    def window(value: str) -> datetime:
        try:
            return epoch if value == "all" else parse_since(value, now)
        except argparse.ArgumentTypeError as e:
            raise argparse.ArgumentTypeError(f"{e} (or all)") from None

    ap.add_argument("--since", type=window, default="7d")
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
    if unread:
        print(f"{many(len(unread), 'log')} could not be read, so NOT checked: {', '.join(clean(str(p), 200) for p in unread[:3])}")
    if args.session:
        found = [s for s in sessions if s.id.startswith(args.session)]
        print("\n\n".join(timeline(s, topic) for s in found) or f"no session {args.session} from this repo in the window")
        return 0 if found else 1

    # The repo whose PRs gh lists. With one remote there is nothing to ask.
    slug = slugs[0] if slugs else ""
    if len(slugs) > 1 and not args.no_live:
        slug = (gh("repo", "view", "--json", "nameWithOwner") or {}).get("nameWithOwner", slug).lower()

    old, sessions = [s for s in sessions if s.old], [s for s in sessions if not s.old]
    shown, waiting = ([s for s in part if any(s.hits(topic))] if topic else part for part in (sessions, old))
    start = "all logs" if args.since == epoch else "since " + f"{args.since:%Y-%m-%d %H:%M}".removesuffix(" 00:00")
    print(f"# {slug or roots[0]}, {start} (times are UTC): {many(len(shown), 'session')}" + (f" on the topic, of {len(sessions)}" if topic else ""))
    if oldest is None:
        print("NO CLAUDE LOGS FOUND besides this session: Claude Code's history was not checked")
    elif oldest > args.since.timestamp():
        print(f"OLDEST CLAUDE LOG last used {datetime.fromtimestamp(oldest, timezone.utc):%Y-%m-%d}: any session last used before that is only in git and PR history")
    # With a topic, the sessions most about it get the space, however old they are.
    ranked = sorted(shown, key=lambda s: s.hits(topic), reverse=True) if topic else shown
    full = {id(s) for s in ranked[: args.limit]}
    for session in shown:
        if id(session) in full:
            print("\n" + digest(session, topic, slug))
    if rest := [s for s in shown if id(s) not in full]:
        print(f"\n## {many(len(rest), 'less relevant session' if topic else 'older session')}, titles and open questions only (--session ID opens one)")
        print(*(title_line(s, slug) for s in rest), sep="\n")
    if waiting:
        print(f"\n## {many(len(waiting), 'session')} from before the window, with a question still open (--session ID opens one)")
        print(*(title_line(s, slug) for s in waiting), sep="\n")
    if maybe:
        print("\n## Gone folders that may be this repo's (work done in them is NOT above)")
        for folder, ids in sorted(maybe.items())[:10]:
            print(f"- {clean(folder, 300)} ({many(len(ids), 'session')}, e.g. {ids[-1]})")
        if len(maybe) > 10:
            print(f"- and {len(maybe) - 10} more")
    if unrelated:
        print(f"\n{many(len(unrelated), 'other gone folder')} left out: no PR links the work there to this repo")
        name = re.escape(slug.split("/")[-1] or Path(roots[0]).name)
        if alike := sorted(f for f in unrelated if re.search(rf"(?<![A-Za-z0-9]){name}(?![A-Za-z0-9])", f, re.IGNORECASE)):
            print(f"{len(alike)} of them have its name in their path: {', '.join(clean(f, 200) for f in alike[:5])}{', …' if len(alike) > 5 else ''}")
    if not args.no_live:
        linked = {pr for s in (*shown, *waiting) for pr in s.prs if isinstance(pr[1], int)}
        numbers = {n for repo, n in linked if repo == slug}
        elsewhere = {f"{repo}#{n}" for repo, n in linked if repo != slug}
        # A session about the topic can link many PRs. Only when it links one is that sure to be on the topic too.
        about = {n for s in (*shown, *waiting) if topic and len(s.prs) == 1 and s.hits(topic)[0] for repo, n in s.prs if repo == slug}
        prs = fetch_prs(numbers)
        print("\n## Live now: worktrees and branches", *live_worktrees(trees, prs), sep="\n")
        print("\n## Live now: PRs (yours, and those the sessions linked)", *live_prs(prs, numbers, topic, args.since.strftime("%Y-%m-%d"), elsewhere, about), sep="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
