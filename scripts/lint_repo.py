#!/usr/bin/env python3
"""Lint for mistakes that reviews of this repo kept finding. Run from the repo root by check.sh.

- A test file that check.sh, or for a skill's own scripts the pre-commit hook, never runs.
- `uv run` of one of our scripts without --no-config (reads uv.toml from the current folder), without --no-project
  (for non-`--script` calls, reads pyproject.toml), or without `--directory /` or an explicit `--python` path (uv still
  probes and executes `.venv` from the current or an ancestor folder, which can be someone else's branch).
- git file lists read without -z or core.quotePath=false: git prints café.txt as "caf\\303\\251.txt".
- A script that is started with plain python3 but doesn't load on Python 3.9, the oldest python3 our machines have.

Exit 1: something to fix. Exit 2: the lint could not look.
"""
import ast
import re
import shutil
import subprocess
import sys
from pathlib import Path

OLDEST = "3.9"
FIXTURES = re.compile(r"^skills/[^/]+/evals/files/|^evals/[^/]+/files/")
TEST = re.compile(r"(^|/)(test_[^/]+\.py|[^/]+_(?:test|spec)\.py|check_cases\.py|[^/]+-harness\.mjs)$")
# Tests that can't run on a developer's machine or in CI, with the reason.
BY_HAND = {"skills/address-review/evals/test_post.py": "needs the fresh offline sandbox that EVAL.md describes"}
UV_RUN = re.compile(
    r"\buv\b(?P<pre>(?:[ \t\0]+(?:-[A-Za-z]+|--[\w-]+)(?:=[^\s\0`|;&]+|[ \t\0]+(?!-|run\b)[^\s\0`|;&]+)?)*)[ \t\0]+run\b(?P<rest>[^\n`|;&]*)"
)
UV_VALUE_FLAGS = {
    "--directory", "-C", "--python", "-p",
    "--with", "-w", "--with-requirements", "--with-editable", "--env-file",
    "--project", "--package", "--group", "--only-group", "--extra",
    "--index", "--index-url", "--extra-index-url", "--default-index",
    "--find-links", "--cache-dir", "--config-file", "--color", "--link-mode",
    "--resolution", "--prerelease", "--python-platform", "--exclude-newer",
}
LISTS = re.compile(r"--name-only|--name-status|\bls-files\b|\bls-tree\b|\bstatus\b.*--porcelain")
SAFE_COMMON = re.compile(r"core\.quotePath=false|-coz\b|--error-unmatch")
SHELL_TEST_Z = re.compile(r"(?:\[\[?|\btest)\s+-z\b")
SAFE_GIT_Z_SH = re.compile(r"(?<![\w-])-z\b")
SAFE_GIT_Z_PY = re.compile(r"['\"]-z['\"]")
DIRECT_GIT = re.compile(r"\b(?:run|Popen|check_output|check_call)\(\s*[\[(]?\s*['\"]git['\"]")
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
            if not re.search(rf"(?:(?<![\w./-])|\$(?:\{{PWD\}}|PWD)/){re.escape(f)}(?![\w./-])", text):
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
            uv_opts = m["pre"].replace("\0", " ").split()
            i = 0
            while i < len(words):
                w = words[i]
                if w == "--":
                    break
                if w in UV_VALUE_FLAGS:
                    uv_opts.extend(words[i : i + 2])
                    i += 2
                    continue
                if not w.startswith("-"):
                    break
                uv_opts.append(w)
                i += 1
            script = next((name for w in words if (name := Path(w.strip("\"'()")).name) in ours), "")
            shebang = text.startswith("#!") and "\n" not in text[: m.start()]
            wrapper = '"$@"' in words or "--no-project" in uv_opts
            if not (script or shebang or wrapper):
                continue
            pairs = [(w, uv_opts[j + 1] if j + 1 < len(uv_opts) else "") for j, w in enumerate(uv_opts)]
            dir_val = next((w.split("=", 1)[1] if "=" in w else nxt for w, nxt in pairs if w == "--directory" or w.startswith("--directory=")), "").strip("\"'")
            py_val = next((w.split("=", 1)[1] if "=" in w else nxt for w, nxt in pairs if w in ("--python", "-p") or w.startswith("--python=")), "").strip("\"'")
            venv_safe = dir_val == "/" or py_val.startswith("/")
            is_script = any(o in uv_opts for o in ("--script", "-s", "--gui-script"))
            missing = [o for o in ("--no-config", *(() if is_script else ("--no-project",))) if o not in uv_opts]
            if not venv_safe:
                missing.append("--directory / (or --python <path>)")
            if missing:
                line = len(re.findall(r"[\n\0]", text[: m.start()])) + 1
                found.append(f"{f}:{line}: uv run {script or 'wrapper'} needs {' and '.join(missing)}: uv reads settings and .venv from the current folder, which can be someone else's branch")
    return found


def has_git_helper(text):
    """True when the file defines a `git()` helper or `GIT` command constant that sets core.quotePath=false."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return False
    for node in tree.body:
        is_git_def = isinstance(node, ast.FunctionDef) and node.name == "git"
        is_git_const = isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "GIT" for t in node.targets)
        if (is_git_def or is_git_const) and any(isinstance(c, ast.Constant) and c.value == "core.quotePath=false" for c in ast.walk(node)):
            return True
    return False


def quoted_names(files, read):
    found = []
    for f in files:
        if TEST.search(f) or f.startswith("evals/") or "/evals/" in f or f == "scripts/lint_repo.py":
            continue
        if not (f.endswith((".py", ".sh")) or f.startswith(".githooks/")):
            continue
        text = read(f)
        # A git() helper that always sets it, here or in a script of ours that this one imports, covers its calls, not a direct run("git", ...).
        imported = set(re.findall(r"^(?:from|import) (\w+)", text, re.MULTILINE))
        helper = f.endswith(".py") and any(has_git_helper(read(x)) for x in files if x == f or x.endswith(".py") and Path(x).stem in imported)
        safe_z = SAFE_GIT_Z_PY if f.endswith(".py") else SAFE_GIT_Z_SH
        for n, line in enumerate(text.splitlines(), 1):
            cleaned = line if f.endswith(".py") else SHELL_TEST_Z.sub("", line)
            if not LISTS.search(line) or SAFE_COMMON.search(line) or safe_z.search(cleaned) or line.lstrip().startswith("#") or "# names not read" in line:
                continue
            if f.endswith(".py") and not re.search(r"['\"](--name-only|--name-status|ls-files|ls-tree|status)['\"]", line):
                continue  # text, not a call
            if helper and not DIRECT_GIT.search(line):
                continue
            found.append(f"{f}:{n}: git quotes names like café.txt here. Use -z, or -c core.quotePath=false (\"# names not read\" when only emptiness counts)")
    return found


def old_python(files, read):
    scripts = [
        f for f in files
        if f.endswith(".py") and not TEST.search(f) and not re.match(r"evals/|.*/evals/", f)
        and not re.match(r"#!.*\buv run\b", read(f))
        and not re.search(r"^# /// script$", read(f), re.MULTILINE)
    ]
    if not scripts:
        return ["no script to load on Python " + OLDEST + ": is the file filter wrong?"]
    python = shutil.which("python" + OLDEST)
    if not python and shutil.which("uv"):
        r = subprocess.run(["uv", "python", "find", "--system", "--no-config", "--no-project", OLDEST], capture_output=True, text=True, check=False)
        python = r.stdout.strip() if r.returncode == 0 else None
    if not python:
        return [f"Python {OLDEST} is not installed, so no script was loaded on it: uv python install {OLDEST}"]
    found = []
    for f in scripts:
        r = subprocess.run([python, "-I", "-B", "-c", LOAD, str(Path(f).parent), f], capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL)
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
