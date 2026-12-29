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
DATASET_INPUT = re.compile(r"((?:skills/[^/]+/evals|evals/[^/]+)/)files/")

WORD = re.compile(r"""\d*[<>]+&?|[()]+|[;&|]+|(?:'[^']*'|"[^"]*"|\\.|[^\s;&|'"\\<>()])+""")
UV_VALUES = """--allow-insecure-host --cache-dir --config-setting --color --config-file --config-settings-package
    --default-index --directory --env-file --exclude-newer --exclude-newer-package --extra --extra-index-url
    --find-links --fork-strategy --group --index-url --index --index-strategy --keyring-provider --link-mode
    --no-binary-package --no-build-isolation-package --no-build-package --no-extra --no-group --no-sources-package
    --only-group --package --python --prerelease --project --upgrade-package --python-platform --refresh-package
    --reinstall-package --resolution --with-editable --with-requirements --with --preview-features"""
NODE_VALUES = """--allow-fs-read --allow-fs-write --build-snapshot-config --conditions --cpu-prof-dir --cpu-prof-interval
    --cpu-prof-name --diagnostic-dir --disable-proto --disable-warning --dns-result-order --env-file
    --env-file-if-exists --experimental-config-file --experimental-default-type --experimental-loader
    --experimental-sea-config --experimental-test-isolation --heap-prof-dir --heap-prof-interval --heap-prof-name
    --heapsnapshot-near-heap-limit --heapsnapshot-signal --icu-data-dir --import --input-type --inspect-port --debug-port
    --inspect-publish-uid --loader --localstorage-file --max-http-header-size --openssl-config --redirect-warnings
    --report-dir --report-directory --report-filename --report-signal --require --secure-heap --secure-heap-min
    --snapshot-blob --test-concurrency --test-coverage-branches --test-coverage-exclude --test-coverage-functions
    --test-coverage-include --test-coverage-lines --test-name-pattern --test-reporter --test-reporter-destination
    --test-shard --test-skip-pattern --test-timeout --title --trace-event-categories --trace-event-file-pattern
    --trace-require-module --unhandled-rejections --watch-path"""
VARIABLE = re.compile(r"\$(?:\w+|[@*]|\{[^}]*\})")
# Per runner: the options that start something else than a script, and those whose value is the next word.
OPTIONS = {
    "python": (r"-[bBdEhiIOPqRsSuvVx]*[cm].*|-", r"-[bBdEhiIOPqRsSuvVx]*[WX]|--check-hash-based-pycs"),
    "node": (r"-[ep].*|--(eval|print|run)(=.*)?|-", r"-[rC]|" + "|".join(NODE_VALUES.split())),
    "uv": (r"-[qvnUs]*m|--module|-", r"-[qvnUs]*[CfipPw]|" + "|".join(UV_VALUES.split())),
}
SCRIPT = re.compile(r"[\w./][\w./-]*\.(?:py|[cm]?js)", re.ASCII)
TOOLS = ("ruff", "shellcheck", "skillevaluator tier1")

EXPECTATIONS = ("expected_output", "expected_skill", "expected_script", "acceptable_skills", "assertions")
LISTS = ("acceptable_skills", "assertions")
TEXT_CHANGED = "text changed; behavioral effect unknown"
RERUNS = {"rerun-passed": "passed", "rerun-failed": "failed", "not-rerun": "not rerun", "unknown": "unknown"}
DECLARATION = re.compile(r"Verification change: reason=(test-correction|requirement-change|coverage-expansion); "
                         f"previous-check=({'|'.join(RERUNS)})")
FENCE = re.compile(r"((?:[ \t>]|[-*+][ \t]|\d{1,9}[.)][ \t])*)(`{3,}(?=[^`]*$)|~{3,})(.*)")
COMMENT_BLOCK = re.compile(r"(?:[ \t>]|[-*+][ \t]|\d{1,9}[.)][ \t])*<!--")
RAW_BLOCK = re.compile(r"[ \t>]*<(?:\?|!(?!--)|(?:pre|script|style|textarea)\b)", re.IGNORECASE)
MAY_SPAN_LINES = re.compile(r"<[A-Za-z]|^[ \t>]*\[.*\]:")

OPERATIONS = {"A": "added", "D": "deleted", "M": "modified", "R": "renamed", "T": "type changed"}
MAX_BLOB = 1 << 20
BUDGET = 32768
OMITTED_LINE_ROOM = 256
CUT = "  - details omitted"
GIT_ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")} | {
    "GIT_NO_REPLACE_OBJECTS": "1", "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""}


def git(*args):
    return subprocess.run(["git", *args], env=GIT_ENV, capture_output=True, check=True).stdout


def fork_of(base, head):
    for sha in (base, head):
        if git("rev-parse", "--verify", "--end-of-options", sha + "^{commit}") != f"{sha}\n".encode():
            raise ValueError("not a full commit ID")
    if git("rev-parse", "--is-shallow-repository") != b"false\n":
        raise ValueError("shallow repository")
    (fork,) = git("merge-base", "--all", base, head).decode().split()
    return fork


def changes(fork, head):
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
    if DATASET_INPUT.match(path):
        return None
    return next((name for name, patterns in WATCHED.items() if any(matches(path, p) for p in patterns)), None)


def escape(path):
    return "".join(c if " " <= c <= "~" and c not in "`\\<>&|" else f"\\x{ord(c):02x}" for c in path)


def read(mode, sha):
    if mode not in ("100644", "100755") or int(git("cat-file", "-s", sha)) > MAX_BLOB:
        raise ValueError("not a readable file")
    data = git("cat-file", "blob", sha)
    if b"\0" in data:
        raise ValueError("binary")
    return data.decode()


def script_of(words):
    if words[:2] == ["uv", "run"]:
        runner, args = "uv", iter(words[2:])
    elif re.fullmatch(r"run_py|python[\d.]*|node", words[0]):
        runner, args = "node" if words[0] == "node" else "python", iter(words[1:])
    else:
        return None
    no_script, takes_value = OPTIONS[runner]
    for word in args:
        if re.fullmatch(no_script, word):
            return None
        if re.fullmatch(takes_value, word):
            next(args, None)
        elif SCRIPT.fullmatch(word):
            return word
        elif not word.startswith("-") and not VARIABLE.fullmatch(word):
            return script_of([word, *args]) if runner == "uv" and word != "uv" else None
    return None


def invocation(line):
    words = []
    tokens = iter(WORD.findall(line))
    for word in tokens:
        if word[0] in "#;&|":
            break
        if word[-1] in "<>" or word[-2:] in ("<&", ">&"):
            next(tokens, None)
        elif word[0] not in "()" and (words or word not in ("if", "!")):
            words.append(word.strip("'\""))
    if not words:
        return None
    command = " ".join(words) + " "
    return script_of(words) or next((tool for tool in TOOLS if command.startswith(tool + " ")), None)


def invocations(text):
    return set(map(invocation, text.split("\n"))) - {None}


def check_changes(before, after):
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
    pointer = f"`/evals/{position - 1}/{field}`"
    server = os.environ.get("GITHUB_SERVER_URL", "")
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    if (re.fullmatch(r"https://[A-Za-z0-9.-]+(?::\d+)?", server)
            and re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+", repository)):
        url = f"{server}/{repository}/blob/{sha}/{quote(path.encode('latin-1'))}"
        return f" · [{side}]({url}) {pointer}"
    return f" · {side} {sha} `{escape(path)}` {pointer}"


def expectation_changes(before, after, fork_side, head_side):
    old, new = cases(before), cases(after)
    details = []
    for key, (position, case) in new.items():
        if key not in old:
            continue
        was_at, was = old[key]
        for field in EXPECTATIONS:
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


def shown_lines(body):
    """The lines of a PR body that are certain to show as text. It stops where that gets doubtful."""
    lines = body.replace("\r\n", "\n").split("\n")
    last_close = max((number for number, line in enumerate(lines) if "-->" in line), default=-1)
    fence = None
    in_comment = in_paragraph = doubtful = False
    for number, line in enumerate(lines):
        blank = not line.strip()
        match = FENCE.match(line)
        if fence:
            container, marks = fence
            if match and match[2].startswith(marks) and not match[3].strip():
                if match[1] != container:
                    return
                fence = None
            elif not line.startswith(container.rstrip() if ">" in container else container) and (
                    ">" in container or not blank):
                return
            continue
        if match:
            prefix = match[1]
            has_marker = re.search(r"[-*+\d]", prefix)
            if (in_comment or doubtful or "\t" in prefix or "    " in prefix or (has_marker and ">" in prefix)
                    or (in_paragraph and re.search(r"\d", prefix))):
                return
            fence = prefix if ">" in prefix else " " * len(prefix), match[2]
            in_paragraph = False
            continue
        if in_comment and "-->" not in line:
            continue
        if blank:
            in_paragraph = doubtful = False
            continue
        if RAW_BLOCK.match(line):
            return
        if not (in_comment or doubtful or line.startswith("    ")):
            yield line.strip(" ")
        _, opened, rest = line.rpartition("<!--")
        in_comment = bool(opened and "-->" not in rest and (COMMENT_BLOCK.match(line) or number < last_close))
        doubtful = doubtful or bool(MAY_SPAN_LINES.search(line))
        in_paragraph = True


def declared():
    reason = rerun = "unknown"
    try:
        with open(os.environ["GITHUB_EVENT_PATH"], "rb") as event:
            body = json.load(event)["pull_request"]["body"]
        (line,) = [line for line in shown_lines(body) if line.startswith("Verification change:")]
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
        room -= OMITTED_LINE_ROOM
    omitted = 0
    for count, intro, details in rows:
        later -= least(intro, details)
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
    except Exception:
        sys.exit("verification_changes: cannot compare; give two full commit IDs, with full history")
    sys.stdout.buffer.write(report.encode())


if __name__ == "__main__":
    main()
