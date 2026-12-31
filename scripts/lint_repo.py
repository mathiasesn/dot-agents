#!/usr/bin/env python3
"""Lint for mistakes that reviews of this repo kept finding. Run from the repo root by check.sh.

- A test file that check.sh, or for a skill's own scripts the pre-commit hook, never runs.

Exit 1: something to fix. Exit 2: the lint could not look.
"""
import re
import subprocess
import sys
from pathlib import Path

FIXTURES = re.compile(r"^skills/[^/]+/evals/files/|^evals/[^/]+/files/")
TEST = re.compile(r"(^|/)(test_[^/]+\.py|check_cases\.py|[^/]+-harness\.mjs)$")
# Tests that can't run on a developer's machine or in CI, with the reason.
BY_HAND = {"skills/address-review/evals/test_post.py": "needs the fresh offline sandbox that EVAL.md describes"}


def tracked():
    out = subprocess.run(["git", "ls-files", "-z"], capture_output=True, check=True).stdout.decode()
    return [f for f in out.split("\0") if f and Path(f).is_file() and not FIXTURES.search(f)]


def commands(text):
    """The lines that aren't comments, with continued ones joined."""
    joined = re.sub(r"\\\n\s*", " ", text)
    return "\n".join(x for x in joined.splitlines() if not x.lstrip().startswith("#"))


def unrun_tests(files, read):
    found = []
    runners = {"scripts/check.sh": commands(read("scripts/check.sh")), ".githooks/pre-commit": commands(read(".githooks/pre-commit"))}
    for f in filter(TEST.search, files):
        if f in BY_HAND:
            continue
        for runner, text in runners.items():
            if runner == ".githooks/pre-commit" and not re.match(r"skills/[^/]+/(scripts|tests)/", f):
                continue
            if not re.search(rf"(?<![\w./-]){re.escape(f)}(?![\w./-])", text):
                found.append(f"{f}: {runner} never runs it. Add it there, or to BY_HAND in scripts/lint_repo.py with the reason")
    return found


def main():
    try:
        files = tracked()
        texts = {f: Path(f).read_text(encoding="utf-8") for f in files if f.endswith((".md", ".py", ".sh", ".js", ".mjs", ".yml")) or f.startswith(".githooks/")}
        found = [x for rule in (unrun_tests,) for x in rule(files, texts.__getitem__)]
    except (OSError, UnicodeDecodeError, KeyError, subprocess.CalledProcessError) as e:
        print(f"ERROR: lint_repo.py could not look: {e!r}", file=sys.stderr)
        return 2
    for x in found:
        print(f"ERROR: {x}", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
