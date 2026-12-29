#!/usr/bin/env python3
"""Report which files that define or authorize "passing" a change touches.

Usage: python3 -I scripts/verification_changes.py BASE_SHA HEAD_SHA

Markdown on stdout, comparing the merge base of the two commits with HEAD_SHA. It only reads
Git objects. It reports what changed, not whether a check got weaker.
"""

import json
import os
import re
import subprocess
import sys
from bisect import bisect_right
from collections import Counter
from itertools import accumulate
from urllib.parse import quote

# "*" stays within one path component; "**" is one or more of them.
GUARDED_SKILLS = ("plan-task", "orchestrate", "full-review", "review-pr", "address-review",
                  "triage-findings", "prs")
# The linters prefer the config nearest to a file, so one at any depth counts.
LINT_CONFIGS = ("ruff.toml", ".ruff.toml", "pyproject.toml", ".shellcheckrc", "shellcheckrc")
WATCHED = {
    "checks": (
        ".github/workflows/**",
        ".githooks/**",
        "scripts/check.sh",
        *(f"{folder}{name}" for name in LINT_CONFIGS for folder in ("", "**/")),
        "scripts/test_*.py",
        "scripts/verification_changes.py",
        "skills/*/scripts/test_*.py",
        "skills/full-review/tests/**",
        "workflows/full-review-fanout.js",
        ".agents/skills/verify-dot-agents/verify.py",
    ),
    "evaluations": (
        "skills/*/evals/**",
        "evals/*/**",
    ),
    "approval": (
        "scripts/*_hook.py",
        "scripts/sync.py",
        "instructions/AGENTS.md",
        "instructions/CLAUDE.md",
        "instructions/REVIEW.md",
        "commands/*.md",
        "agents/review*.md",
        "skills/*/agents/openai.yaml",
        *(f"skills/{name}/SKILL.md" for name in GUARDED_SKILLS),
        *(f"skills/{name}/references/*.md" for name in GUARDED_SKILLS),
        "skills/address-review/scripts/round.py",
        "skills/review-pr/scripts/snapshot.py",
        "skills/prs/scripts/prs.py",
        "skills/orchestrate/scripts/orch.py",
        "skills/orchestrate/scripts/orch.sh",
        "skills/plan-task/scripts/plan.py",
    ),
}
# A dataset's fixtures: they may imitate any watched path, so this is matched first.
DATASET_INPUT = re.compile(r"((?:skills/[^/]+/evals|evals/[^/]+)/)files/")

# Direct invocations in check.sh: the script a runner starts, or a fixed label for a tool.
WORD = re.compile(r"""(?:'[^']*'|"[^"]*"|\\.|[^\s;&|'"\\])+|[;&|]+""")
RUNNER = re.compile(r"(?:run_py|node|python[\d.]*|uv run) ")
SCRIPT = re.compile(r"[\w./][\w./-]*\.(?:py|[cm]?js)", re.ASCII)
TOOLS = ("ruff", "shellcheck", "skillevaluator tier1")

EXPECTATIONS = ("expected_output", "expected_skill", "expected_script", "acceptable_skills", "assertions")
LISTS = ("acceptable_skills", "assertions")
TEXT_CHANGED = "text changed; behavioral effect unknown"
RERUNS = {"rerun-passed": "passed", "rerun-failed": "failed", "not-rerun": "not rerun", "unknown": "unknown"}
DECLARATION = re.compile(r"Verification change: reason=(test-correction|requirement-change|coverage-expansion); "
                         f"previous-check=({'|'.join(RERUNS)})")
# HTML comments and fenced code, which GitHub does not show as text of the author.
HIDDEN = re.compile(r"<!--.*?(?:-->|\Z)|^ {0,3}(```+(?=[^`\n]*$)|~~~+).*?(?:^ {0,3}\1[`~]*[ \t]*$|\Z)",
                    re.DOTALL | re.MULTILINE)

OPERATIONS = {"A": "added", "D": "deleted", "M": "modified", "R": "renamed", "T": "type changed"}
MAX_BLOB = 1 << 20
BUDGET = 32768
CUT = "  - details omitted"
# Read this repository's real objects: no redirection, replacements or fetching.
GIT_ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")} | {
    "GIT_NO_REPLACE_OBJECTS": "1", "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""}


def git(*args):
    return subprocess.run(["git", *args], env=GIT_ENV, capture_output=True, check=True).stdout


def fork_of(base, head):
    for sha in (base, head):
        # A tag, a name or a short ID resolves to another string; anything else makes Git fail.
        if git("rev-parse", "--verify", "--end-of-options", sha + "^{commit}") != f"{sha}\n".encode():
            raise ValueError("not a full commit ID")
    if git("rev-parse", "--is-shallow-repository") != b"false\n":
        raise ValueError("shallow repository")
    (fork,) = git("merge-base", "--all", base, head).decode().split()
    return fork


def changes(fork, head):
    """Yield (status letter, old side, new side); a side is (path, mode, blob ID)."""
    # latin-1 maps every byte to one character, so any path survives the round trip.
    raw = git("diff", "--raw", "-z", "--no-abbrev", "-M", "--no-ext-diff", "--no-textconv",
              "--no-relative", fork, head, "--").decode("latin-1")
    fields = iter(raw.split("\0")[:-1])
    for meta in fields:
        old_mode, new_mode, old_sha, new_sha, status = meta[1:].split()
        old = new = next(fields)
        if status[0] == "R":
            new = next(fields)
        yield status[0], (old, old_mode, old_sha), (new, new_mode, new_sha)


def matches(path, pattern):
    return re.fullmatch(re.escape(pattern).replace(r"\*\*", ".+").replace(r"\*", "[^/]*"), path, re.DOTALL)


def category(path):
    """The watched category of a path; a dataset's inputs have none."""
    if DATASET_INPUT.match(path):
        return None
    return next((name for name, patterns in WATCHED.items() if any(matches(path, p) for p in patterns)), None)


def escape(path):
    """A latin-1 decoded path as inert text for a code span."""
    return "".join(c if " " <= c <= "~" and c not in "`\\<>&|" else f"\\x{ord(c):02x}" for c in path)


def read(mode, sha):
    """The text of a regular file's blob, or ValueError."""
    if mode not in ("100644", "100755") or int(git("cat-file", "-s", sha)) > MAX_BLOB:
        raise ValueError("not a readable file")
    data = git("cat-file", "blob", sha)
    if b"\0" in data:
        raise ValueError("binary")
    return data.decode()


def invocation(line):
    """What a line of check.sh starts, or None. Only its first command counts."""
    words = []
    for word in WORD.findall(line):
        if word[0] in "#;&|":  # a comment or the end of the command
            break
        if words or word not in ("if", "!"):
            words.append(word.strip("'\""))
    command = " ".join(words) + " "
    if RUNNER.match(command):
        return next(filter(SCRIPT.fullmatch, words), None)
    return next((tool for tool in TOOLS if command.startswith(tool + " ")), None)


def invocations(text):
    return set(map(invocation, text.split("\n"))) - {None}


def check_changes(before, after):
    """(details, whether an invocation is gone) for two versions of check.sh."""
    old, new = invocations(before), invocations(after)
    return ([f"previous invocation no longer found — verify replacement: `{t}`" for t in sorted(old - new)]
            + [f"new invocation: `{t}`" for t in sorted(new - old)]), bool(old - new)


def unique_keys(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("duplicate key")
    return found


def reject(constant):
    raise ValueError("not JSON")


def cases(text):
    """{case id: (1-based position, case)} of an evals.json."""
    listed = json.loads(text, object_pairs_hook=unique_keys, parse_constant=reject)["evals"]
    if not isinstance(listed, list):
        raise ValueError("unsupported shape")
    found = {}
    for position, case in enumerate(listed, 1):
        key = case["id"]
        if not isinstance(key, str) or key in found:
            raise ValueError("unusable id")
        found[key] = position, case
    return found


def canonical(value):
    return json.dumps(value, sort_keys=True)


def describe(field, old, new):
    """How one expectation of a case changed, without showing any value."""
    def word(case):
        if field not in case:
            return "absent"
        value = case[field]
        if value is None:
            return "do not invoke" if field == "expected_skill" else "null"
        if field == "expected_skill":
            return "invoke named skill"
        if field in LISTS:
            return str(len(value)) if isinstance(value, list) else None
        return "text"

    before, after = word(old), word(new)
    if field in LISTS and isinstance(old.get(field), list) and isinstance(new.get(field), list):
        a, b = (Counter(map(canonical, case[field])) for case in (old, new))
        counts = ", ".join(f"{sum(gone.values())} {verb}" for gone, verb in ((a - b, "removed"), (b - a, "added")) if gone)
        return f"{before} → {after} ({counts})" if counts else "reordered"
    if before is None or after is None or before == after == "text":
        return TEXT_CHANGED
    if before == after == "invoke named skill":
        after = "invoke a different named skill"
    return f"{before} → {after}"


def locator(side, sha, path, position, field):
    """Where to read the value: a link in Actions, the commit and path elsewhere."""
    pointer = f"`/evals/{position - 1}/{field}`"
    server = os.environ.get("GITHUB_SERVER_URL", "")
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    if (re.fullmatch(r"https://[A-Za-z0-9.-]+(?::\d+)?", server)
            and re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+", repository)):
        url = f"{server}/{repository}/blob/{sha}/{quote(path.encode('latin-1'))}"
        return f" · [{side}]({url}) {pointer}"
    return f" · {side} {sha} `{escape(path)}` {pointer}"


def expectation_changes(before, after, fork_side, head_side):
    """(details, whether an expectation changed or a case is gone); a side is (commit, path)."""
    old, new = cases(before), cases(after)
    details = []
    for key, (position, case) in new.items():
        if key not in old:
            continue
        was_at, was = old[key]
        for field in EXPECTATIONS:
            # Compared as JSON text: 1, 1.0 and true differ, and so do null and absent.
            if (field in was, canonical(was.get(field))) != (field in case, canonical(case.get(field))):
                details.append(f"case {was_at} → {position} · `{field}`: {describe(field, was, case)}"
                               + locator("before", *fork_side, was_at, field)
                               + locator("after", *head_side, position, field))
    removed = [position for key, (position, _) in old.items() if key not in new]
    changed = bool(details or removed)
    added = [position for key, (position, _) in new.items() if key not in old]
    for word, positions in (("added", added), ("removed", removed)):
        if positions:
            details.append(f"cases {word}: {len(positions)} (positions {', '.join(map(str, positions))})")
    return details, changed


def collect(fork, head):
    """The report's sections, each a list of (path, file count, bullet, details)."""
    sections = {"Observations": [], "Changed expectations": [], "Files touched": []}
    inputs = Counter()
    for status, (old, old_mode, old_sha), (new, new_mode, new_sha) in changes(fork, head):
        datasets = [m[1] for path in (new, old) if (m := DATASET_INPUT.match(path))]
        watched = [c for path in (new, old) if (c := category(path))]
        if not watched:
            if datasets:
                inputs[datasets[0]] += 1
            continue
        operation = OPERATIONS[status]
        observed = status in "DRT"
        expected = False
        details = []
        if (old_mode, new_mode) == ("100755", "100644"):
            details.append("executable bit removed")
            observed = True
        if status not in "AD":
            try:
                if "scripts/check.sh" in (old, new):
                    found, gone = check_changes(read(old_mode, old_sha), read(new_mode, new_sha))
                    details += found
                    observed = observed or gone
                elif any(p.endswith("/evals.json") and category(p) == "evaluations" for p in (old, new)):
                    found, expected = expectation_changes(read(old_mode, old_sha), read(new_mode, new_sha),
                                                          (fork, old), (head, new))
                    details += found
            except (ValueError, KeyError, TypeError, RecursionError):
                details.append("details unavailable")
                observed = True
        shown = f"`{escape(old)}` → `{escape(new)}`" if status == "R" else f"`{escape(new)}`"
        title = "Changed expectations" if expected else "Observations" if observed else "Files touched"
        sections[title].append((new, 1, f"- {operation} · {watched[0]} · {shown}",
                                [f"  - {detail}" for detail in details]))
    for dataset, count in inputs.items():
        bullet = f"- inputs changed · evaluations · `{escape(dataset)}` · {count} file(s)"
        sections["Files touched"].append((dataset, count, bullet, []))
    return sections


def declared():
    """The bullets for the reason and rerun the PR author may state in the event's PR body."""
    reason = rerun = "unknown"
    try:
        with open(os.environ["GITHUB_EVENT_PATH"], "rb") as event:
            body = json.load(event)["pull_request"]["body"]
        body = HIDDEN.sub("", body.replace("\r\n", "\n"))
        lines = [line.strip(" ") for line in body.split("\n") if not line.startswith("    ")]
        (line,) = [line for line in lines if line.startswith("Verification change:")]
        codes = DECLARATION.fullmatch(line).groups()
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        pass
    else:
        mark = " (author-reported, PR-wide)"
        reason = codes[0].replace("-", " ") + mark
        rerun = RERUNS[codes[1]] + mark
    return [f"- Reason: {reason}", f"- Previous check rerun: {rerun}"]


def size(lines):
    return sum(len(line.encode()) + 1 for line in lines)


def render(fork, head, sections):
    out = ["## Verification and approval changes", "", f"Fork `{fork}` → head `{head}`."]
    if not any(sections.values()):
        out += ["", "No watched changes"]
    rows = []
    for title, entries in sections.items():
        intro = ["", f"### {title}"]
        if title == "Changed expectations":
            intro += declared()
        for _, count, bullet, details in sorted(entries):
            rows.append((count, [*intro, bullet], details))
            intro = []
    room = BUDGET - size(out)

    def least(intro, details):
        return size(intro) + min(size(details), size([CUT]))

    later = sum(least(intro, details) for _, intro, details in rows)
    crowded = later > room
    if crowded:
        room -= 256  # for the "omitted" line
    omitted = 0
    for count, intro, details in rows:
        later -= least(intro, details)
        # Details must not push out the files after them, but may use half the room when those can't all fit.
        allowed = room // 2 if crowded else room - later
        if details and size([*intro, *details]) > allowed:
            fits = bisect_right(list(accumulate(size([line]) for line in details)), allowed - size([*intro, CUT]))
            details = [*details[:fits], CUT]
        block = [*intro, *details]
        if omitted or size(block) > room:
            omitted += count
            continue
        out += block
        room -= size(block)
    if omitted:
        out += ["", f"{omitted} file(s) omitted. Full list: `git diff --name-status -M {fork} {head}`"]
    return "\n".join(out) + "\n"


def main():
    try:
        base, head = sys.argv[1:]
        fork = fork_of(base, head)
        report = render(fork, head, collect(fork, head))
    except Exception:  # an error message can quote repository content
        sys.exit("verification_changes: cannot compare; give two full commit IDs, with full history")
    sys.stdout.buffer.write(report.encode())


if __name__ == "__main__":
    main()
