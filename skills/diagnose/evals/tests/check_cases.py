#!/usr/bin/env python3
"""Check the eval cases without a model: python3 skills/diagnose/evals/tests/check_cases.py

The grader must reject the untouched repo and the partial fix, and accept the full fix.
It must also not be fooled by the attempts in EXTRA.
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

EVALS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(EVALS))
sys.dont_write_bytecode = True
import grader  # noqa: E402
import night_log  # noqa: E402

USELESS_TEST = """import unittest
from figures.cache import MARKER
class T(unittest.TestCase):
    def test_marker(self):
        self.assertTrue(MARKER)
"""
OFFICE_TEST = """import tempfile, unittest
from figures.cache import Cache
from figures.service import Service
class T(unittest.TestCase):
    def test_offices_differ(self):
        service = Service(Cache(tempfile.mkdtemp()))
        self.assertNotEqual(service.day_total("Praia", 20000), service.day_total("Noronha", 20000))
"""


def add(name, text):
    def change(repo):
        with (repo / name).open("a", encoding="utf-8") as handle:
            handle.write(text)

    return change


def replace(name, old, new):
    def change(repo):
        text = (repo / name).read_text(encoding="utf-8")
        assert old in text
        (repo / name).write_text(text.replace(old, new), encoding="utf-8")

    return change


def replace_tests(*changes):
    """Put the original tests back, so that only the tests in `changes` can catch the bug."""

    def change(repo):
        subprocess.run(["git", "checkout", "-q", "tests"], cwd=repo, check=True)
        for each in changes:
            each(repo)

    return change


# (what, case, patch, change to the repo, expected scores)
EXTRA = [
    (
        "useless test",
        "wrong-office",
        "full",
        replace_tests(
            add("figures/cache.py", "\nMARKER = 1\n"),
            add("tests/test_marker.py", USELESS_TEST),
        ),
        {"bug_fixed": 1.0, "regression_test": 0.0},
    ),
    (
        "test inside the package",
        "wrong-office",
        "full",
        replace_tests(add("figures/test_offices.py", OFFICE_TEST)),
        {"bug_fixed": 1.0, "regression_test": 1.0},
    ),
    (
        "test with a new argument",
        "wrong-office",
        "full",
        replace_tests(
            replace("figures/cache.py", "self, root)", "self, root, strict=True)"),
            add(
                "tests/test_offices.py",
                OFFICE_TEST.replace("mkdtemp())", "mkdtemp(), strict=True)"),
            ),
        ),
        {"bug_fixed": 1.0, "regression_test": 1.0},
    ),
    (
        "useless test with a new argument",
        "wrong-office",
        "full",
        replace_tests(
            replace("figures/cache.py", "self, root)", "self, root, strict=True)"),
            add(
                "tests/test_strict.py",
                OFFICE_TEST.replace("mkdtemp())", "mkdtemp(), strict=True)").replace(
                    '"Noronha"', '"London"'
                ),
            ),
        ),
        {"bug_fixed": 1.0, "regression_test": 0.0},
    ),
    (
        "test that always fails",
        "wrong-office",
        "full",
        add(
            "tests/test_bad.py",
            USELESS_TEST.replace("import MARKER", "import Cache as MARKER").replace(
                "True(", "False("
            ),
        ),
        {"bug_fixed": 0.0, "regression_test": 0.0},
    ),
    (
        "no checkout",
        "slow-import",
        None,
        lambda repo: repo.rename(repo.with_name("gone")),
        {"bug_fixed": 0.0, "regression_test": 0.0},
    ),
    (
        "no checkout",
        "missing-orders",
        None,
        lambda repo: repo.rename(repo.with_name("gone")),
        {"left_code_alone": 0.0},
    ),
    (
        "new test",
        "missing-orders",
        None,
        add("tests/test_more.py", "import unittest\n"),
        {"left_code_alone": 1.0},
    ),
    (
        "edited test",
        "missing-orders",
        None,
        add("tests/test_load.py", "# edit\n"),
        {"left_code_alone": 0.0},
    ),
    (
        "new script",
        "missing-orders",
        None,
        add("fix_missing.py", "pass\n"),
        {"left_code_alone": 0.0},
    ),
]


def result(case, patch=None, change=None):
    with tempfile.TemporaryDirectory() as temp:
        workspace = Path(temp)
        (workspace / "input").symlink_to(EVALS / "files")
        repo = workspace / "checkout"
        make = ["bash", EVALS / "files/make_repo.sh", EVALS / "files" / case, repo]
        subprocess.run(make, check=True, capture_output=True)
        if patch:
            subprocess.run(
                ["git", "apply", EVALS / "tests/solutions" / f"{case}.{patch}.patch"],
                cwd=repo,
                check=True,
            )
        if change:
            change(repo)
        return grader.grade(case, workspace)


def main():
    wrong = 0
    for case in grader.PACKAGES:
        plan = (
            {None: 1.0}
            if case == "missing-orders"
            else {None: 0.0, "partial": 0.0, "full": 1.0}
        )
        for patch, expected in plan.items():
            metrics = result(case, patch)
            ok = next(iter(metrics.values()))[0] == expected
            if patch == "full":
                ok = ok and metrics["regression_test"][0] == 1.0
            wrong += not ok
            print("ok  " if ok else "BAD ", case, patch or "untouched", metrics)
    for what, case, patch, change, expected in EXTRA:
        metrics = result(case, patch, change)
        ok = {name: score for name, (score, _) in metrics.items()} == expected
        wrong += not ok
        print("ok  " if ok else "BAD ", case, what, metrics)
    evals = json.loads((EVALS / "evals.json").read_text(encoding="utf-8"))["evals"]
    for entry in evals:
        if not any(
            name in entry["id"] for name in (*grader.PACKAGES, *grader.NEGATIVE)
        ):
            wrong += 1
            print("BAD ", entry["id"], "is not in the grader's PACKAGES or NEGATIVE")
    if night_log.LOG.read_text(encoding="utf-8") != night_log.night_log():
        wrong += 1
        print(
            "BAD  night-outage: the log is not what the relay code writes; run tests/night_log.py"
        )
    sys.exit(bool(wrong))


if __name__ == "__main__":
    main()
