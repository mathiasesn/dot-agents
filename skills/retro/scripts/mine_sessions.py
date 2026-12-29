#!/usr/bin/env python3
"""Rank what the user keeps typing across Claude Code sessions.

Usage: mine_sessions.py [--since 30d|YYYY-MM-DD] [--root DIR] [--project TEXT] [--top N]

Counts only what a person sent, answers in question dialogs included: headless
runs, subagents, hooks and compaction summaries are skipped. Read-only. Likely
secrets are masked in the output.
"""

import argparse
import json
import os
import re
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Runs of claude -p and of the Agent SDK.
HEADLESS = {"sdk-cli", "sdk-py", "sdk-ts"}
HUMAN_SOURCES = {"typed", "queued", "suggestion_accepted"}
BLOCKS = re.compile(r"<(system-reminder|pasted_content|ide_opened_file|ide_selection)\b.*?</\1\b[^>]*>", re.DOTALL)
# Only at the start, where the app writes it: a message can also quote one.
COMMAND = re.compile(r"\s*(?:<command-message>.*?</command-message>\s*)?<command-name>/?([^<\s]+)</command-name>", re.DOTALL)
# What else the app writes in the user's rows, by name: a user can paste <my-element> too. Their own words can follow.
APP_BLOCKS = re.compile(
    r"\A(?:\s*<(command-(?:message|name|args)|local-command-[a-z]+|bash-(?:input|stdout|stderr)|task-notification|ci-monitor-event|side-sessions-event"
    r"|preview-annotation-context|create-pr-command)\b[^>]*>.*?</\1\b[^>]*>)+\s*",
    re.DOTALL,
)
# Its rows without a closing tag, and its notice.
APP_TEXT = re.compile(r"<(?:artifact-content|bash|local-command)-|\[Request interrupted")
# A short plain word after "**Token:**" is prose. A scheme is not: the secret comes after it.
PROSE = r"\s*(?!(?:bearer|basic)\b)[A-Za-z'’]{1,7}[.,;:!?)]*(?:\s|\Z)"
# A type hint: str, str | None, Dict[str, str]. From the first bracket to the last is one piece: matching each pair can take forever.
NAMES = r"[\w.]+(?:\s*\|\s*[\w.]+)*"
TYPE = NAMES + r"(?:(?:\[[^\n]{0,200}\]|<[^\n]{0,200}>)(?:\s*\|\s*" + NAMES + r")?)?"
# With its prefix (f"") or escaped as in JSON (\\"a\\"). Strings in a row are one value, and so is """text""".
STRING = re.compile(r"(?:(?:\$|[BFRUbfru]{0,2})(?:\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*')|\\\"(?:\\\\\\\"|(?!\\\").)*\\\")+", re.DOTALL)
OR = r"(?:\s+or\s+|\s*(?:\|\||\?\?)\s*)"
# The next piece of a bare value, up to a space or a string joined to it (||"x"), and of what is in its brackets.
BARE = re.compile(r"[(\[{]|(?!(?:\|\||\?\?|&&|\+)(?:\$|[BFRUbfru]{0,2})[\"'`])(?:[^\s(\[{|?&+]+|[|?&+])")
BRACKETED = re.compile(STRING.pattern + r"|[^()\[\]{}\"'\\]+|.", re.DOTALL)
TEMPLATE = re.compile(r"`(?:\\.|[^`\\])*`", re.DOTALL)
# A string, or a lone quote that opens one: not the one in "it's".
QUOTED = re.compile(STRING.pattern + r"|(?<![\w\\])[\"'`]", re.DOTALL)
# A YAML block (password: |) is every line indented as far as its first. A private key goes on to the end of the text.
BLOCK = re.compile(r"[|>][+\-\d]{0,2}[ \t]*(?:#[^\n]*|\r)?\n(?:[ \t]*\r?\n)*([ \t]+)[^\n]*(?:\n(?:\1[^\n]*|[ \t]*\r?(?=\n)))*")
PRIVATE_KEY = r"(?:-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----|PuTTY-User-Key-File-\d+: ).*"
FENCE = re.compile(r"(?:>[ \t]*)*(`{3,}|~{3,}).*?(?:(?P<closed>\1)|\Z)", re.DOTALL)
LABELLED_KEY = re.compile(r"\\?[\"'`]?" + PRIVATE_KEY, re.DOTALL)
# What joins a value to the next one in code. Two short plain words after "password: x or" are prose, unless a string or a word like Summer2024 follows.
TALK = r"(?![ \t]+[A-Za-z'’]{1,7}[ \t]+(?!(?:or|and|if|else|is|in)\b)[A-Za-z'’]{1,7}[.,;:!?)]*(?:\s|\Z)(?![^\n]{0,500}?(?:[\"`]|(?<!\w)'|[A-Za-z]\d|\d[A-Za-z])))"
JOINED = re.compile(
    r"[ \t]*(?:\\?\r?\n[ \t]*)?(?:\|\||\?\?|\?(?=[\s:])|\+|(?:&&?|[%.])\s*(?=[\"'`]))|\.\w+\(|[ \t]+(?=[\"'])"
    r"|(?:[ \t]*(?:\\?\r?\n[ \t]+)?(?:(?:or|and)\b" + TALK + r"|if\s[^\n]{1,200}?\selse\b)|(?<=\w)[ \t]+\(|(?<=\bawait)[ \t]|(?<=\bnew)[ \t])"
)
# A string in code. A lone quote or an apostrophe must not reach to the next one, paragraphs later.
CODE_STRING = r"[BFRUbfru]{0,2}(?:\"\"\".*?\"\"\"|'''.*?'''|\"(?:\\.|[^\"\\\n]|\n(?![ \t]*\r?\n))*\"|'(?:\\.|[^'\\\n])*')"
# The rest of a line of code, with the lines its strings and operators go on to. A + in the first column is a line of a diff.
LINE = re.compile(
    r"(?:[\"'`]?" + PRIVATE_KEY + r"|(?<![\w\\])" + CODE_STRING + "|" + TEMPLATE.pattern
    + r"|(?:\|\||\?\?|&&|[+?:%(\[{\\]|\b(?:or|and|if|else)\b)[ \t]*\r?\n|\r?\n[ \t]*(?:\|\||\?\?|&&|[?:][ \t]|(?:or|and|if|else)\b)|\r?\n[ \t]+\+|[^\n])*",
    re.DOTALL,
)
# A value is only followed this far, which keeps masking fast.
VALUE_CHARS = 500
# None and an environment lookup without a default are no secret.
NO_SECRET = re.compile(r"(?:None|os\.(?:[Gg]etenv|environ(?:\.get)?)[(\[]\s*" + STRING.pattern + r"\s*[)\]])[,;:)\]}]*", re.DOTALL)
SECRET_NAME = r"(?:secret[ _-](?:access[ _-])?key|password|passwd|passphrase|(?:db|database|smtp|mail|ssh|ftp|user|admin|root|mysql|pg|postgres|redis)[_-]?pass(?![A-Za-z])|(?-i:(?<=[A-Z0-9]_)PASS(?![A-Za-z]|\s*[:=]\s*(?:\d{1,4}|[Tt]rue|[Ff]alse)(?![^\s,;)])))|pwd|secret|(?<!max_)token(?!_(?:count|limit|budget|usage)|izer)|api[_ -]?key|access[_-]key|account[_-]?key|private[_-]?key)"
# "the token: should we rotate it?" asks something.
ASKS = r"\s+(?:should|shall|can|could|would|will|do|does|did|is|are|if|when|why|how|what|where|who|which)[ \t]+[A-Za-z]"
# What a password or token "is" when no value follows.
STATE = r"(?:not|no|never|used|read|stored|saved|kept|set|sent|passed|loaded|checked|created|rotated|needed|required|optional|missing|empty|valid|invalid|wrong|masked|hidden|expired|revoked|stale|in)"
# Unless one does: is saved: x, is set to x, is stored as x. After "is missing:" a short plain word is prose.
STATED = (
    r"\s+(?:(?:set|saved|stored|kept|sent|passed|loaded|created|rotated|read|used)\s*[:=]|(?:set|reset|changed|updated|rotated)\s+to\b(?!\s+(?:be|expire)\b)\s*[:=]?"
    r"|(?:set|saved|stored|kept|sent|passed|loaded)\s+as\b(?!\s+(?:an?|the)\s)\s*[:=]?|" + STATE + r"(?:\s+" + STATE + r"){0,2}\s*[:=](?!" + PROSE + r"))"
)
GAP = r"(?:\s|\\\r?\n)"  # with a shell's line continuation
COOKIE = r"(?:\"[^\"\n]*\"|[^\s;\"'`]+)"
PICK = re.compile(r"^\s*\d+(?:\s*,\s*\d+)*\s*(?:[.,):](?!\d)|$)\s*")
LIST_ITEM = re.compile(r"^\s*\d+[.)]\s", re.MULTILINE)
NO = re.compile(r"^(no|nope|none|not|skip|stop|cancel|hold)\b|\b(don['’]?t|do not|never)\b", re.IGNORECASE)
YES = re.compile(r"^(y|yes|ok|okay|go|go ahead|continue|do it|sure|post|push|commit|open|clean up)\b", re.IGNORECASE)
SECRET = re.compile(
    PRIVATE_KEY +
    r"|\b(?:gh[pousr]_|github_pat_|glpat-|sk-|hf_|xox[baprs]-|[sr]k_(?:live|test)_|whsec_|AIza)[A-Za-z0-9_-]{10,}"
    r"|\b(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Z0-9])"
    r"|\bnpm_[A-Za-z0-9]{36}"
    r"|\bhooks\.slack\.com/(?:services|workflows|triggers)/\S+"
    r"|\beyJ[\w-]+\.[\w-]+(?:\.[\w-]*)?"
    r"|(?i:\bbearer)" + GAP + r"+\S{8,}"
    r"|(?i:\bauthorization[\"']?\s*[:=]\s*[\"']?(?:basic|token|api-?key|key|digest))" + GAP + r"+\S+"
    r"|(?<!\S)(?:-[sSfkLvig]*u|--user)=?" + GAP + r"*(?!\d+:\d+(?!\S))[\"']?[^\s:]+:\S+"
    # A call with a secret's name and a string: getenv("DB_PASSWORD", "x"), config("DB_PASSWORD", default="x").
    r"|(?P<label>(?i:\(\s*[\"'][\w.-]{0,100}" + SECRET_NAME + r"\w{0,100}[\"']\s*,[^\"'()]{0,100}?(?=\b[bfru]{1,2}[\"']|[\"'])"
    # A label (DB_PASSWORD=, "token": , **Password:**, password: str =, the secret is, env("TOKEN") or) or a flag (--api-key x), and its scheme (Bearer). Its value starts there: see value_end.
    # {"name": "DB_PASSWORD", "value": "x"}, also over two lines of YAML, <password>x</password> and sshpass -p x.
    r"|\bname[\"']?\s*[:=]\s*[\"']?[\w.-]{0,100}" + SECRET_NAME + r"\w{0,100}[\"']?,?\s{1,100}[\"']?value[\"']?\s*[:=]\s*"
    r"|<[\w:-]{0,100}" + SECRET_NAME + r">(?=[^<\n]{1,500}</)\s*|\bsshpass\s+-p" + GAP + r"*|\bredis-cli\b[^\n|;&]{0,200}?\s(?:-a|--pass)" + GAP + r"+|\bgh\s+secret\s+set\b[^\n|;&]{0,200}?\s(?:--body(?![\w-])|-b)=?" + GAP + r"*|--(?:password|token)-stdin" + GAP + r"*<<<\s*|\baws_(?:secret_access_key|session_token)" + GAP + r"+(?=\S{16})"
    r"|(?:" + SECRET_NAME + r"[A-Za-z0-9_]{0,100}(?:-(?:access-)?key)?(?:[ \t]\[(?:None|\*+\w*)\](?=:))?(?:\\?[\"'*`]*\]?\s*(?::=|=>|={2,3}|(?:!|\|\||\?\?|&&|\+)={1,2}|:\s*" + TYPE + r"(?:\s+=(?!=)|=(?=\s*[\"']))|[:=](?!=|" + ASKS + r")(?:(?<![*`].)`*(?![*`])|[*`]*(?![*`])(?!" + PROSE + r")))|\\?[\"']?\s*\bis\b(?:\s+(?:now|still|currently)\b)?(?:" + STATED + r"|(?!\s+" + STATE + r"[.,;:!?)]*(?:\s|\Z))(?:\s*[:=])?)|(?:[\"'][)\]]" + OR + r"|\s*(?:\|\||\?\?)\s*)(?=[bfru]{0,2}[\"']))"
    r"|(?<![\w-])--[\w-]*(?:password|passwd|passphrase|secret|token|(?:api|access|account|secret)[-_]?key)(?:[-_](?:access[-_])?key)?(?:\s*=+|\s|[\"']\s*,(?=\s*[\"'])))" + GAP + r"*(?:<<<\s*)?(?:(?:\\[\"']|`)?(?:bearer|basic)" + GAP + r"+|[!&][\w/-]+[ \t]+)?)(?=\S))|(?!(?:(?<=http)|(?<=https))://(?:localhost|[\w-]+\.[\w.-]+):(?:\d{1,5}[?#,;)\]}]|\$\w+/))://[^/\s:@]*:(?!\d{1,5}[\"'`>](?!\w))(?:[^/\s]+|(?!(?:\d{1,5}|\$[A-Z_]+|\$?\{[^/\s]*\})/)[^\s\"'`<>()\[\]]{1,200})@|(?<=://)(?=[a-z_-]*[A-Z0-9])[^/\s:@]{16,}(?=@)|(?P<keep>\b(?i:(?:set-)?cookie)[\"']?:\s*[\"']?[^\s;=\"']+=)" + COOKIE + r"(?:;\s*[^\s;=\"']+=(?:" + COOKIE + r")?)*",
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
        try:
            return now - timedelta(days=int(m[1]))
        except OverflowError:
            raise argparse.ArgumentTypeError(f"{value} is too far back") from None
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
    if row.get("type") != "user" or row.get("entrypoint") in HEADLESS:
        return False
    if any(row.get(k) for k in ("isSidechain", "isMeta", "isCompactSummary", "isVisibleInTranscriptOnly")):
        return False
    source, origin = row.get("promptSource"), row.get("origin")
    if source == "sdk" and row.get("entrypoint") == "claude-desktop":
        # The desktop app logs typed messages like this.
        return isinstance(origin, dict) and origin.get("kind") == "human"
    # The VS Code extension logs typed messages as "sdk" too, without an origin.
    if source is not None and not (source == "sdk" and row.get("entrypoint") == "claude-vscode"):
        return source in HUMAN_SOURCES
    # Older rows have no promptSource. Keep them, and those of VS Code, unless they name another origin.
    return not isinstance(origin, dict) or origin.get("kind") == "human"


def normalise(text: str) -> str:
    text = PICK.sub("", text).lower()
    text = re.sub(r"https?://\S+", "<url>", text)
    text = re.sub(r"\b(?=[0-9a-f]*\d)[0-9a-f]{7,40}\b|\d+", "N", text)
    return re.sub(r"[\s.,;:!?]+", " ", text).strip()


def bare_end(text: str, start: int, limit: int) -> int:
    """Where an unquoted value ends. cfg.get("a", "b")["c"] is one value."""
    at, depth, cut = start, 0, min(limit, start + VALUE_CHARS)
    while at < cut:
        piece = (BRACKETED if depth else BARE).match(text, at, cut)
        if not piece:
            return at
        depth += (piece[0] in ("(", "[", "{")) - (depth > 0 and piece[0] in (")", "]", "}"))
        at = piece.end()
    if not depth and cut == limit:
        return at
    # Too long to follow, or a bracket that never closes: the line when it has strings, else the first word.
    return (LINE if re.compile("[^\n]{0,2000}?[\"'`]").match(text, start, limit) else re.compile(r"\S+")).match(text, start, limit).end()


def value_end(text: str, label: re.Match) -> int:
    """Where the value of a label ends. When code joins it to something (or "x", + "x"), that is the end of the line."""
    start = label.end()
    if fence := FENCE.match(text, start):
        # After "Password:" on the last line of a code block, the fence closes that block: no other fence or a sentence follows it.
        closes = not fence["closed"] or re.compile(r"\s*\n\s*(?:[^\s`~]+[ \t]+){2}\S").match(text, fence.end(1))
        return start if closes and "\n" in label[0] and text.count(fence[1][:3], 0, start) % 2 else fence.end()
    if whole := BLOCK.match(text, start) or LABELLED_KEY.match(text, start):
        return whole.end()
    # In "x?token=abc" -H "y", the value ends with the string it is in.
    before = text[max(0, start - VALUE_CHARS) : start].rpartition("\n")[2]
    opened = [quote for quote in QUOTED.findall(before) if len(quote) == 1] if re.search("[\"'`]", before) else []
    # Unless the string starts with the label, a quote with more of a word after it is part of the value: '90s token=ab'cd.
    # A backtick there starts the next piece of code.
    whole_string = re.search(r"[\"'`][\w-]*=\Z", before)
    closing = re.compile(r"(?<!\\)" + opened[-1] + ("" if whole_string else r"(?:(?<=`)|(?![\w-]))")).search(text, start + 1, start + VALUE_CHARS) if opened else None
    limit = closing.start() if closing else len(text)
    if opened and text[start] == opened[-1] and text[start - 1] == "=" and re.compile(r"[\s+.&,;:)\]}|]|\Z").match(text, start + 1):
        # That string ends right after the label: "?token=" + "x".
        end, limit = start + 1, len(text)
    elif closing and (text[start - 1] == "`" or whole_string):
        end = limit  # `x y`, "TOKEN=x y"
        if re.compile(r"[\"']+[\w+/=@#%^*!-]").match(text, limit):
            end = re.compile(r"\S+").match(text, limit).end()  # "TOKEN=${X:-"default"}"
    elif label[0].startswith("<"):
        return text.index("</", start)
    elif string := STRING.match(text, start) or TEMPLATE.match(text, start):
        end = string.end()
        if re.search(r":?[-=][\"']\Z", string[0]) and (default := re.compile(r"[^\n]{0,500}?[\"']\}[^\s,;)]*").match(text, end)):
            return default.end()  # TOKEN="${X:-"default"}"
    else:
        end = bare_end(text, start, limit)
        # The end of a sentence, or of the brackets the label is in: if (token == x) { ... In TypeScript, a! || "x" goes on.
        if text[end - 1] in ".,;:!?" and not re.compile(r"(?<=!)\s*(?:\|\||\?\?)").match(text, end):
            return end
        if text[end - 1] in ")]}" and not re.compile(r"[(\[{]").search(text, start, end):
            return end
    if re.search(r"\bis\b[\w\s:=]*\Z", label[0], re.IGNORECASE) or not JOINED.match(text, end, limit):
        return end
    line = LINE.match(text, end, limit).end()
    return end + len(text[end:line].rstrip(" \t\r;,)]}"))


def redact(text: str) -> str:
    out, at = [], 0
    while found := SECRET.search(text, at):
        end = value_end(text, found) if found["label"] else found.end()
        if found["label"] and (end == found.end() or NO_SECRET.fullmatch(text, found.end(), end)):
            out.append(text[at:end])
        else:
            # "is the token expired?" is still a question when its last word is masked.
            asks = "?" if re.search(r"\?[^\w\s]*\Z", text[max(found.start(), end - 20) : end]) else ""
            # The name stays, so --topic still finds it.
            named = re.compile(SECRET_NAME + r"\w{0,100}", re.IGNORECASE)
            name = named.search(text, found.start(), found.end()) if found["label"] else None
            kept = name.end() if name else max(found.start(), found.end("keep"))
            out += [text[at:kept] + " " * bool(name), "[masked]", asks]
        at = end
    return "".join([*out, text[at:]])


def dialog_answers(row: dict):
    """Yield (question, chosen label) for each answer given in a question dialog."""
    result = row.get("toolUseResult")
    answers = result.get("answers") if isinstance(result, dict) else None
    if isinstance(answers, dict):
        for question, chosen in answers.items():
            for label in chosen if isinstance(chosen, list) else [chosen]:
                yield question, str(label)


def collect(root: Path, since: datetime, project: str):
    """Return ([(session, text)], [(session, question, label)], [(session, command)], unreadable line count)."""
    messages, answers, commands, seen, bad = [], [], [], set(), 0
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
                answers += ((path.stem, q, label) for q, label in dialog_answers(row))
                text = BLOCKS.sub("", text_of((row.get("message") or {}).get("content"))).strip()
                if command := COMMAND.match(text):
                    commands.append((path.stem, command[1]))
                    continue
                text = APP_BLOCKS.sub("", text)
                if text and not APP_TEXT.match(text):
                    messages.append((path.stem, text))
    return messages, answers, commands, bad


def kind_of(*texts: str) -> str:
    return next((name for text in texts for name, rx in KINDS if rx.search(text)), "bare or other")


def examples(sessions) -> str:
    return f"(e.g. {', '.join(list(dict.fromkeys(sessions))[-3:])})"


def by_count(groups: dict) -> list:
    return sorted(groups.items(), key=lambda kv: -len(kv[1]))


def summarise(messages, answers, commands, top: int) -> str:
    kinds, groups, command_sessions = defaultdict(list), defaultdict(list), defaultdict(list)
    for session, question, label in answers:
        if len(label) <= 300 and not NO.search(label):
            kinds[kind_of(label, question)].append(session)
    for session, name in commands:
        command_sessions[name].append(session)
    for session, text in messages:
        pick = PICK.match(text) and len(LIST_ITEM.findall(text)) < 2
        body = PICK.sub("", text)
        if len(text) <= 300 and (pick or (YES.match(text) and len(text) <= 80)) and not NO.search(body):
            kinds[kind_of(body)].append(session)
        if len(text) <= 400 and (key := normalise(text)):
            groups[key].append((session, text))
    sessions = {s for s, *_ in messages + answers}
    dialogs = f" and {len(answers)} dialog answers" if answers else ""
    out = [
        f"{len(messages)} messages{dialogs} in {len(sessions)} sessions; "
        f"{sum(map(len, kinds.values()))} were approvals or option picks",
        "",
        "## Approvals and picks, by what they allowed",
        *(f"{len(v):4}  {len(set(v)):3} sessions  {k}  {examples(v)}" for k, v in by_count(kinds)),
        "",
        "## Repeated messages (2+ sessions)",
    ]
    repeated = [(len(v), len({s for s, _ in v}), v) for v in groups.values()]
    repeated = sorted((r for r in repeated if r[1] >= 2), key=lambda r: (-r[1], -r[0]))
    for n, n_sessions, rows in repeated[:top]:
        sample = " ".join(redact(rows[-1][1]).split())[:160]
        out.append(f"{n:4}  {n_sessions:3} sessions  {sample}  {examples(s for s, _ in rows)}")
    out += ["", "## Slash commands", *(f"{len(v):4}  /{c}  {examples(v)}" for c, v in by_count(command_sessions)[:top])]
    return "\n".join(out)


def main(argv=None) -> int:
    now = datetime.now(timezone.utc)
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--since", type=lambda v: parse_since(v, now), default="30d")
    ap.add_argument("--root", type=Path, default=config / "projects")
    ap.add_argument("--project", default="", help="only this repo: its folder name or full path")
    ap.add_argument("--top", type=int, default=40)
    args = ap.parse_args(argv)
    if not args.root.is_dir():
        print(f"no session logs at {args.root}", file=sys.stderr)
        return 2
    # Claude Code names a log folder after the path, with every other character written as "-".
    project = re.sub(r"[^A-Za-z0-9]", "-", args.project.rstrip("/"))
    if project and not any(project in p.name for p in args.root.iterdir()):
        print(f"no project folder matches {args.project!r}; pass the repo's folder name, without the owner", file=sys.stderr)
        return 1
    messages, answers, commands, bad = collect(args.root, args.since, project)
    if not messages and not answers and not commands:
        print("no messages in that period", file=sys.stderr)
        return 1
    print(summarise(messages, answers, commands, args.top))
    if bad:
        print(f"\n{bad} unreadable lines skipped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
