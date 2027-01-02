#!/usr/bin/env python3
"""Tests for lint_repo.py: each rule on a mistake it must name, and on correct code it must leave alone."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import lint_repo


def lint(rule, files):
    return rule(list(files), files.__getitem__)


def test_unrun_tests():
    test = "skills/a/scripts/test_a.py"
    listed = {"scripts/check.sh": f"  run_py \\\n    {test}\n", ".githooks/pre-commit": f"check '^skills/a/' {test}\n", test: ""}
    assert lint(lint_repo.unrun_tests, listed) == []
    assert lint(lint_repo.unrun_tests, listed | {
        "scripts/check.sh": f'uv run --directory / --no-config --no-project python "$PWD/{test}"\n',
        ".githooks/pre-commit": f'uv run --directory / --no-config --no-project python "${{PWD}}/{test}"\n',
    }) == []
    for runner in ("scripts/check.sh", ".githooks/pre-commit"):
        for text in ("", f"# run_py {test}\n", f"# run_py \\\n  {test}\n", f"run_py {test}.bak\n", f"run_py old/{test}\n"):
            (found,) = lint(lint_repo.unrun_tests, listed | {runner: text})
            assert found.startswith(f"{test}: {runner} never runs it"), found
    runners = {"scripts/check.sh": "", ".githooks/pre-commit": ""}
    # pre-commit is only required to list skill tests under skills/<name>/(scripts|tests)/; other tests only need check.sh.
    for other in ("scripts/test_x.py", "scripts/feature_test.py", "scripts/feature_spec.py", "evals/x/tests/check_cases.py"):
        assert len(lint(lint_repo.unrun_tests, runners | {other: ""})) == 1, other
    assert len(lint(lint_repo.unrun_tests, runners | {"skills/a/tests/b-harness.mjs": ""})) == 2
    assert lint(lint_repo.unrun_tests, runners | dict.fromkeys(lint_repo.BY_HAND, "")) == []


def test_unsafe_uv():
    ours = {"skills/a/scripts/a.py": "", "README.md": ""}
    for text, missing in (
        ("uv run --script ~/.claude/skills/a/scripts/a.py x", "--no-config and --directory / (or --python <path>)"),
        ("uv run --no-config --script ~/.claude/skills/a/scripts/a.py x", "--directory / (or --python <path>)"),
        ("uv run scripts/a.py", "--no-config and --no-project and --directory / (or --python <path>)"),
        ("uv run --no-project python a.py", "--no-config and --directory / (or --python <path>)"),
        ("uv run --no-config --no-project --python '>=3.11' python a.py", "--directory / (or --python <path>)"),
        ("uv run --directory / --no-config python -I \"$dir/a.py\"", "--no-project"),
        ("uv run -q \\\n  --directory / --script a.py", "--no-config"),
        ("uv run --directory / --no-project python \"$@\"", "--no-config"),
        ("uv run --no-project --python '>=3.11' python", "--no-config and --directory / (or --python <path>)"),
        ("uv run --no-config --no-project python scripts/a.py -p /tmp/out", "--directory / (or --python <path>)"),
        ("uv run --no-config --no-project python scripts/a.py --directory /", "--directory / (or --python <path>)"),
        ("uv run python scripts/a.py --no-config --no-project --directory /", "--no-config and --no-project and --directory / (or --python <path>)"),
        ("uv run --no-config --no-project -- python scripts/a.py -p /tmp/out", "--directory / (or --python <path>)"),
        ("uv run --no-config --no-project -- --directory / scripts/a.py", "--directory / (or --python <path>)"),
        ("uv run --directory /tmp --no-config --no-project python scripts/a.py", "--directory / (or --python <path>)"),
        ("uv run --directory . --no-config --no-project python scripts/a.py", "--directory / (or --python <path>)"),
        ("uv run --no-config --no-project --python \"$version\" python a.py", "--directory / (or --python <path>)"),
        ("uv run --no-config --script scripts/a.py --directory /", "--directory / (or --python <path>)"),
        ("uv run --gui-script scripts/a.py --no-config --no-project --directory /", "--no-config and --directory / (or --python <path>)"),
        ("uv --no-config run --no-project python scripts/a.py", "--directory / (or --python <path>)"),
        ("uv -q run scripts/a.py", "--no-config and --no-project and --directory / (or --python <path>)"),
        ("uv -qq run scripts/a.py", "--no-config and --no-project and --directory / (or --python <path>)"),
        ("uv -qn run scripts/a.py", "--no-config and --no-project and --directory / (or --python <path>)"),
        ("uv \\\n  run scripts/a.py", "--no-config and --no-project and --directory / (or --python <path>)"),
    ):
        (found,) = lint(lint_repo.unsafe_uv, ours | {"commands/c.md": f"one\n\\\n{text}\n"})
        assert found.startswith("commands/c.md:3: ") and f"needs {missing}:" in found, found
    (found,) = lint(lint_repo.unsafe_uv, {"a.py": "#!/usr/bin/env -S uv run --no-config --script\n"})
    assert "a.py:1: " in found
    for text in (
        "uv run --directory / --no-config --script /opt/a.py",
        "uv run --directory=/ --no-config --script /opt/a.py",
        "uv run --script --directory / --no-config /opt/a.py",
        "uv run -s --directory / --no-config /opt/a.py",
        "uv run --gui-script --directory / --no-config /opt/a.py",
        "uv run --directory / --no-config --python \"$py\" --script a.py",
        "uv run --no-config --no-project --python=/usr/bin/python3 python a.py",
        "uv run --no-config --no-project -p /usr/bin/python3 python a.py",
        "uv --directory / --no-config run --no-project python scripts/a.py -p /tmp/out",
        "uv run --offline --directory / --no-config --no-project --python '>=3.11' python -I \"$PWD/a.py\"",
        "uv run --directory / --no-config --no-project --python \"$py\" python \"$@\"",
        "uv --version\nrun a.py",
        "uv run pytest",  # the project's own command
        "uv run pytest README.md",  # non-Python tracked file, not one of our scripts
        "uv run their.py",
        "Not `uv run`: a.py must not read the folder's settings",
    ):
        assert lint(lint_repo.unsafe_uv, ours | {"commands/c.md": text}) == [], text
    assert lint_repo.UV_RUN.search("uv" + " -q" * 30 + " foo") is None
    assert lint(lint_repo.unsafe_uv, ours | {"notes.txt": "uv run a.py", "test_a.py": "uv run a.py"}) == []


def test_quoted_names():
    for path, text in (
        (".githooks/pre-commit", "staged=$(git diff --cached --name-only)"),
        ("a.sh", "git ls-files | while read -r f; do :; done"),
        ("a.sh", "git status --porcelain"),
        ("a.sh", "[ -z \"$flag\" ] && git diff --name-only"),
        ("a.sh", "[[ -z \"$flag\" ]] && git diff --name-only"),
        ("a.sh", "test -z \"$flag\" && git ls-files"),
        ("a.py", "run('git', 'diff', '--name-status', x)"),
        ("a.py", 'subprocess.run(["git", "ls-tree", "HEAD"])'),
        ("a.py", "GIT = ['-c', 'core.quotePath=false']\nrun('git', 'ls-files')"),  # not through the helper
        ("a.py", "def git(*a): run('git', '-c', 'core.quotePath=false', *a)\nsubprocess.run(['git', 'ls-files'])"),
        ("a.py", "def git(*a): run('git', *a)\ndef f(): git('-c', 'core.quotePath=false', 'status')\ngit('ls-files')"),
        ("a.py", "run('git', 'ls-files')  # no -z"),
        ("a.py", "def broken(:\nrun('git', 'ls-files')"),
    ):
        found = lint(lint_repo.quoted_names, {path: text})
        assert len(found) == 1 and found[0].startswith(f"{path}:{text.count(chr(10)) + 1}: "), (text, found)
    for path, text in (
        (".githooks/pre-commit", "git diff --cached --name-only -z | tr '\\0' '\\n'"),
        (".githooks/pre-push", "names() { outgoing --format= --name-only -z; }"),
        ("a.sh", "git -c core.quotePath=false diff --name-only"),
        ("a.sh", "git ls-files -coz --exclude-standard"),
        ("a.sh", "git ls-files --error-unmatch x"),
        ("a.sh", "# git diff --name-only"),
        ("a.sh", "[ -n \"$(git status --porcelain)\" ] # names not read"),
        ("a.py", "print('see git ls-files')"),
        ("a.py", "GIT = ['-c', 'core.quotePath=false']\ngit('ls-files')"),
        ("a.py", "subprocess.run(['git', 'ls-files', '-z'])"),
        ("notes.md", "git diff --name-only"),
        ("test_a.py", "git('ls-files')"),
        ("evals/x/grader.py", "git('ls-files')"),
        ("skills/a/evals/grade.py", "git('ls-files')"),
    ):
        assert lint(lint_repo.quoted_names, {path: text}) == [], text
    helper = {"skills/b/scripts/shared.py": "def git(*a): run('git', '-c', 'core.quotePath=false', *a)"}
    assert lint(lint_repo.quoted_names, helper | {"skills/a/scripts/a.py": "from shared import git\ngit('ls-files')"}) == []
    assert len(lint(lint_repo.quoted_names, helper | {"skills/a/scripts/a.py": "git('ls-files')"})) == 1
    assert len(lint(lint_repo.quoted_names, helper | {"skills/a/scripts/a.py": "from shared import git\nsubprocess.run(['git', 'ls-files'])"})) == 1


def test_old_python(tmp):
    def load(**files):
        for name, text in files.items():
            Path(tmp, f"{name}.py").write_text(text)
        return lint(lint_repo.old_python, {f"{name}.py": text for name, text in files.items()})

    os.chdir(tmp)
    assert load(ok="import sys\nif __name__ == '__main__':\n    sys.exit(3)\n", helper="", user="import helper\n") == []
    for text, why in (
        ("from datetime import UTC\n", "UTC"),
        ("import tomllib\n", "tomllib"),
        ("def f(x: int | None): pass\n", "TypeError"),
        ("match 1:\n    case 1: pass\n", "SyntaxError"),
    ):
        (found,) = load(new=text)
        assert found.startswith("new.py: does not load on Python 3.9") and why in found, found
    # uv picks the Python for scripts with a uv run shebang or PEP 723 metadata
    assert load(ok="", new="#!/usr/bin/env -S uv run --no-config --script\nimport tomllib\n") == []
    assert load(ok="", new="# /// script\n# requires-python = '>=3.11'\n# ///\nimport tomllib\n") == []
    assert lint(lint_repo.old_python, {"ok.py": "", "evals/x/a.py": "", "skills/a/evals/b.py": "", "test_a.py": ""}) == []
    assert "file filter" in lint(lint_repo.old_python, {"a.sh": ""})[0]
    # -I prevents PYTHONPATH shadowing when loading scripts on Python 3.9
    poison = Path(tmp, "poison")
    poison.mkdir()
    (poison / "json.py").write_text("raise RuntimeError('shadowed')\n")
    old_pp = os.environ.get("PYTHONPATH")
    try:
        os.environ["PYTHONPATH"] = str(poison)
        assert load(ok="import json\n") == []
    finally:
        if old_pp is None:
            os.environ.pop("PYTHONPATH", None)
        else:
            os.environ["PYTHONPATH"] = old_pp
    # --system prevents uv python find from probing a checkout .venv
    uv_bin = shutil.which("uv")
    if uv_bin:
        py39 = subprocess.run([uv_bin, "python", "find", "--system", "--no-config", "--no-project", lint_repo.OLDEST], capture_output=True, text=True, check=False).stdout.strip()
        if py39:
            venv_dir = Path(tmp, ".venv")
            subprocess.run([py39, "-m", "venv", "--without-pip", str(venv_dir)], check=True)
            site = next(venv_dir.glob("lib/python*/site-packages"))
            marker = Path(tmp, "venv_probed")
            (site / "evil.pth").write_text(f"import pathlib; pathlib.Path({str(marker)!r}).write_text('hit')\n")
            only_uv = Path(tmp, "only_uv")
            only_uv.mkdir()
            (only_uv / "uv").symlink_to(uv_bin)
            old_path, old_venv = os.environ["PATH"], os.environ.get("VIRTUAL_ENV")
            try:
                os.environ["PATH"] = str(only_uv)
                os.environ["VIRTUAL_ENV"] = str(venv_dir)
                assert load(ok="import sys\n") == []
                assert not marker.exists(), "old_python probed checkout .venv"
            finally:
                os.environ["PATH"] = old_path
                if old_venv is None:
                    os.environ.pop("VIRTUAL_ENV", None)
                else:
                    os.environ["VIRTUAL_ENV"] = old_venv
    path = os.environ["PATH"]
    try:
        os.environ["PATH"] = tmp
        assert "is not installed" in lint(lint_repo.old_python, {"ok.py": ""})[0]
    finally:
        os.environ["PATH"] = path


def test_command(tmp):
    """The exit codes, on a repo with a name git would quote."""
    def run():
        return subprocess.run([sys.executable, lint_repo.__file__], cwd=tmp, capture_output=True, text=True, check=False)

    assert run().returncode == 2  # not a repo
    subprocess.run(["git", "init", "-q", tmp], check=True)
    for f, text in {
        "scripts/check.sh": "",
        ".githooks/pre-commit": "",
        "scripts/ok.py": "",
        "skills/a/evals/files/test_x.py": "",
        "evals/a/files/test_y.py": "",
        "scripts/gone.py": "",
    }.items():
        Path(tmp, f).parent.mkdir(parents=True, exist_ok=True)
        Path(tmp, f).write_text(text)
    subprocess.run(["git", "add", "-A"], cwd=tmp, check=True)
    Path(tmp, "scripts/gone.py").unlink()
    Path(tmp, "logo.png").write_bytes(b"\xff")
    subprocess.run(["git", "add", "logo.png"], cwd=tmp, check=True)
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
