#!/usr/bin/env python3
"""Tests for lint_repo.py: each rule on a mistake it must name, and on correct code it must leave alone."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import lint_repo


def lint(rule, files):
    return rule(list(files), files.__getitem__)


def test_unrun_tests():
    test = "skills/a/scripts/test_a.py"
    listed = {"scripts/check.sh": f"  run_py {test}\n", ".githooks/pre-commit": f"check '^skills/a/' {test}\n", test: ""}
    assert lint(lint_repo.unrun_tests, listed) == []
    for runner in ("scripts/check.sh", ".githooks/pre-commit"):
        for text in ("", f"# run_py {test}\n", f"run_py {test}.bak\n", f"run_py old/{test}\n"):
            (found,) = lint(lint_repo.unrun_tests, listed | {runner: text})
            assert found.startswith(f"{test}: {runner} never runs it"), found
    runners = {"scripts/check.sh": "", ".githooks/pre-commit": ""}
    # The hook starts check.sh for these, so only check.sh must name them.
    for other in ("scripts/test_x.py", "evals/x/tests/check_cases.py"):
        assert len(lint(lint_repo.unrun_tests, runners | {other: ""})) == 1, other
    assert len(lint(lint_repo.unrun_tests, runners | {"skills/a/tests/b-harness.mjs": ""})) == 2
    assert lint(lint_repo.unrun_tests, runners | dict.fromkeys(lint_repo.BY_HAND, "")) == []


def test_unsafe_uv():
    ours = {"skills/a/scripts/a.py": ""}
    for text, missing in (
        ("uv run --script ~/.claude/skills/a/scripts/a.py x", "--no-config"),
        ("uv run scripts/a.py", "--no-config and --no-project"),
        ("uv run --no-project python a.py", "--no-config"),
        ("uv run --no-config python -I \"$dir/a.py\"", "--no-project"),
        ("uv run -q \\\n  --script a.py", "--no-config"),
        ("uv run --no-project python \"$@\"", "--no-config"),
    ):
        (found,) = lint(lint_repo.unsafe_uv, ours | {"commands/c.md": f"one\n\\\n{text}\n"})
        assert found.startswith("commands/c.md:3: ") and f"needs {missing}:" in found, found
    (found,) = lint(lint_repo.unsafe_uv, {"a.py": "#!/usr/bin/env -S uv run --script\n"})
    assert "a.py:1: " in found
    for text in (
        "uv run --no-config --script a.py",
        "uv run --offline --no-config --no-project --python '>=3.11' python -I a.py",
        "uv run pytest",  # the project's own command
        "uv run their.py",
        "Not `uv run`: a.py must not read the folder's settings",
    ):
        assert lint(lint_repo.unsafe_uv, ours | {"commands/c.md": text}) == [], text
    assert lint(lint_repo.unsafe_uv, ours | {"notes.txt": "uv run a.py", "test_a.py": "uv run a.py"}) == []


def test_command(tmp):
    """The exit codes, on a repo with a name git would quote."""
    def run():
        return subprocess.run([sys.executable, lint_repo.__file__], cwd=tmp, capture_output=True, text=True, check=False)

    assert run().returncode == 2  # not a repo
    subprocess.run(["git", "init", "-q", tmp], check=True)
    for f, text in {"scripts/check.sh": "", ".githooks/pre-commit": "", "scripts/ok.py": "", "skills/a/evals/files/test_x.py": "", "scripts/gone.py": ""}.items():
        Path(tmp, f).parent.mkdir(parents=True, exist_ok=True)
        Path(tmp, f).write_text(text)
    subprocess.run(["git", "add", "-A"], cwd=tmp, check=True)
    Path(tmp, "scripts/gone.py").unlink()
    r = run()
    assert (r.returncode, r.stderr) == (0, ""), r
    Path(tmp, "scripts/test_café.py").write_text("")
    subprocess.run(["git", "add", "-A"], cwd=tmp, check=True)
    r = run()
    assert r.returncode == 1 and "ERROR: scripts/test_café.py: scripts/check.sh never runs it" in r.stderr, r
    Path(tmp, "scripts/check.sh").write_bytes(b"\xff")
    assert run().returncode == 2


if __name__ == "__main__":
    for var in subprocess.run(["git", "rev-parse", "--local-env-vars"], capture_output=True, text=True, check=True).stdout.split():
        os.environ.pop(var, None)
    here = os.getcwd()
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            with tempfile.TemporaryDirectory() as tmp:
                test(*[tmp] * test.__code__.co_argcount)
                os.chdir(here)
    print("ok")
