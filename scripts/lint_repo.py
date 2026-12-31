#!/usr/bin/env python3
"""Lint for mistakes that reviews of this repo kept finding. Run from the repo root by check.sh.

- A test file that check.sh, or for a skill's own scripts the pre-commit hook, never runs.
- `uv run` of one of our scripts without --no-config: uv then reads the uv.toml of the current folder, which can be a
  pull request's checkout. Without --script it needs --no-project too, for that folder's pyproject.toml and .venv.
- git file lists read without -z or core.quotePath=false: git prints café.txt as "caf\\303\\251.txt".
- A script that is started with plain python3 but doesn't load on Python 3.9, the oldest python3 our machines have.

Exit 1: something to fix. Exit 2: the lint could not look.
"""
import re
import shutil
import subprocess
import sys
from pathlib import Path

OLDEST = "3.9"
FIXTURES = re.compile(r"^skills/[^/]+/evals/files/|^evals/[^/]+/files/")
TEST = re.compile(r"(^|/)(test_[^/]+\.py|check_cases\.py|[^/]+-harness\.mjs)$")
# Tests that can't run on a developer's machine or in CI, with the reason.
BY_HAND = {"skills/address-review/evals/test_post.py": "needs the fresh offline sandbox that EVAL.md describes"}
UV_RUN = re.compile(r"\buv run\b(?P<rest>[^\n`|;&]*)")
LISTS = re.compile(r"--name-only|--name-status|\bls-files\b|\bls-tree\b|\bstatus\b.*--porcelain")
SAFE_LIST = re.compile(r"core\.quotePath=false|(?<![\w-])-z\b|-coz\b|--error-unmatch")
LOAD = "import runpy, sys; sys.path.insert(0, sys.argv[1]); runpy.run_path(sys.argv[2], run_name='loaded')"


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


def unsafe_uv(files, read):
    ours = {Path(f).name for f in files if f.endswith(".py")}
    found = []
    for f in files:
        if TEST.search(f) or not (f.endswith((".md", ".py", ".sh", ".js", ".yml")) or f.startswith(".githooks/")) or f == "scripts/lint_repo.py":
            continue
        text = re.sub(r"\\\n", " \0", read(f))  # a continued command, its line still counted
        for m in UV_RUN.finditer(text):
            words = m["rest"].replace("\0", " ").split()
            script = next((Path(w.strip("\"'()")).name for w in words if w.strip("\"'()").endswith(".py")), "")
            shebang = text.startswith("#!") and "\n" not in text[: m.start()]
            wrapper = '"$@"' in words
            if not (script in ours or shebang or wrapper):
                continue
            missing = [o for o in ("--no-config", *(() if "--script" in words else ("--no-project",))) if o not in words]
            if missing:
                line = len(re.findall(r"[\n\0]", text[: m.start()])) + 1
                found.append(f"{f}:{line}: uv run {script or 'wrapper'} needs {' and '.join(missing)}: uv reads settings and code from the current folder, which can be someone else's branch")
    return found


def quoted_names(files, read):
    found = []
    sets_it = re.compile(r"['\"]core\.quotePath=false['\"]")
    for f in files:
        if TEST.search(f) or f.startswith("evals/") or "/evals/" in f or f == "scripts/lint_repo.py":
            continue
        if not (f.endswith((".py", ".sh")) or f.startswith(".githooks/")):
            continue
        text = read(f)
        # A git() helper that always sets it, here or in a script of ours that this one imports, covers its calls, not a direct run("git", ...).
        imported = set(re.findall(r"^(?:from|import) (\w+)", text, re.MULTILINE))
        helper = f.endswith(".py") and any(sets_it.search(read(x)) for x in files if x == f or x.endswith(".py") and Path(x).stem in imported)
        for n, line in enumerate(text.splitlines(), 1):
            if not LISTS.search(line) or SAFE_LIST.search(line) or line.lstrip().startswith("#") or "# names not read" in line:
                continue
            if f.endswith(".py") and not re.search(r"['\"](--name-only|--name-status|ls-files|ls-tree|status)['\"]", line):
                continue  # text, not a call
            if helper and not re.search(r"\brun\(['\"]git['\"]", line):
                continue
            found.append(f"{f}:{n}: git quotes names like café.txt here. Use -z, or -c core.quotePath=false (\"# names not read\" when only emptiness counts)")
    return found


def old_python(files, read):
    scripts = [
        f for f in files
        if f.endswith(".py") and not TEST.search(f) and not re.match(r"evals/|.*/evals/", f)
        and not re.match(r"#!.*\buv run\b", read(f))
    ]
    if not scripts:
        return ["no script to load on Python " + OLDEST + ": is the file filter wrong?"]
    python = shutil.which("python" + OLDEST)
    if not python and shutil.which("uv"):
        r = subprocess.run(["uv", "python", "find", "--no-config", "--no-project", OLDEST], capture_output=True, text=True, check=False)
        python = r.stdout.strip() if r.returncode == 0 else None
    if not python:
        return [f"Python {OLDEST} is not installed, so no script was loaded on it: uv python install {OLDEST}"]
    found = []
    for f in scripts:
        r = subprocess.run([python, "-B", "-c", LOAD, str(Path(f).parent), f], capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL)
        if r.returncode:
            why = (r.stderr.strip().splitlines() or ["no output"])[-1]
            found.append(f"{f}: does not load on Python {OLDEST}, which plain python3 still is on some machines: {why}")
    return found


def main():
    try:
        files = tracked()
        texts = {f: Path(f).read_text(encoding="utf-8") for f in files if f.endswith((".md", ".py", ".sh", ".js", ".mjs", ".yml")) or f.startswith(".githooks/")}
        found = [x for rule in (unrun_tests, unsafe_uv, quoted_names, old_python) for x in rule(files, texts.__getitem__)]
    except (OSError, UnicodeDecodeError, KeyError, subprocess.CalledProcessError) as e:
        print(f"ERROR: lint_repo.py could not look: {e!r}", file=sys.stderr)
        return 2
    for x in found:
        print(f"ERROR: {x}", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
