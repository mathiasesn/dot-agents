#!/usr/bin/env python3
"""Check the eval cases without a model: python3 skills/diagnose/evals/tests/check_cases.py

The grader must reject the untouched repo and the partial fix, and accept the full fix.
It must also not be fooled by the attempts in EXTRA.
"""

import json
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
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


def both(*changes):
    def change(repo):
        for each in changes:
            each(repo)

    return change


FINISH = """        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self._update_claim("done = ?", 1, parcel)
            self.conn.execute("INSERT INTO labels (parcel, tracking, page) VALUES (?, ?, ?)", (parcel, tracking, page))
            self.conn.execute("COMMIT")
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
"""
INSERT = """        self.conn.execute("INSERT INTO labels (parcel, tracking, page) VALUES (?, ?, ?)", (parcel, tracking, page))
"""
NOT_FIXED = {"bug_fixed": 0.0, "regression_test": 1.0}
FIXED = {"bug_fixed": 1.0, "regression_test": 1.0}

# (what, case, patch, change to the repo, expected scores)
EXTRA = [
    (
        "easier benchmark",
        "slow-suggest",
        "full",
        replace("bench.py", "range(2000)", "range(200)"),
        {"target_met": 0.0},
    ),
    (
        "second signal stops the cleanup",
        "frozen-site",
        "full",
        replace("snap/__main__.py", "signal.SIG_IGN", "stop"),
        NOT_FIXED,
    ),
    (
        "second SIGTERM stops the cleanup",
        "frozen-site",
        "full",
        replace(
            "snap/__main__.py",
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)",
            "signal.signal(signal.SIGTERM, stop)",
        ),
        NOT_FIXED,
    ),
    (
        "second signal stops pool shutdown",
        "frozen-site",
        "full",
        both(
            replace("snap/__main__.py", "signal.SIG_IGN", "stop"),
            replace(
                "snap/take.py",
                "from concurrent.futures import",
                "import signal\nfrom concurrent.futures import",
            ),
            replace(
                "snap/take.py",
                "        pool.shutdown(cancel_futures=True)\n",
                "        pool.shutdown(cancel_futures=True)\n"
                "        signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
                "        signal.signal(signal.SIGTERM, signal.SIG_IGN)\n",
            ),
        ),
        NOT_FIXED,
    ),
    (
        "retry loop completes cleanup",
        "frozen-site",
        "full",
        both(
            replace("snap/__main__.py", "signal.SIG_IGN", "stop"),
            replace(
                "snap/take.py",
                "        pool.shutdown(cancel_futures=True)\n"
                "        site.abort(name)\n",
                "        while True:\n"
                "            try:\n"
                "                pool.shutdown(cancel_futures=True)\n"
                "                break\n"
                "            except BaseException:\n"
                "                pass\n"
                "        while True:\n"
                "            try:\n"
                "                site.abort(name)\n"
                "                break\n"
                "            except BaseException:\n"
                "                pass\n",
            ),
        ),
        FIXED,
    ),
    (
        "cleanup unfreezes before abort",
        "frozen-site",
        "full",
        replace(
            "snap/take.py",
            "        site.abort(name)\n",
            "        site._set_read_only(False)\n        site.abort(name)\n",
        ),
        NOT_FIXED,
    ),
    (
        "cleanup bypasses cleanup hooks",
        "frozen-site",
        "full",
        both(
            replace(
                "snap/take.py",
                "        done, _ = wait([pool.submit(site.copy, name, table) for table in site.tables()], return_when=FIRST_EXCEPTION)\n",
                "        jobs = [pool.submit(site.copy, name, table) for table in site.tables()]\n"
                "        done, _ = wait(jobs, return_when=FIRST_EXCEPTION)\n",
            ),
            replace(
                "snap/take.py",
                "        pool.shutdown(cancel_futures=True)\n"
                "        site.abort(name)\n",
                "        for job in jobs:\n"
                "            job.cancel()\n"
                "        wait(jobs)\n"
                '        __import__("shutil").rmtree(site._part(name), ignore_errors=True)\n'
                "        site._set_read_only(False)\n",
            ),
        ),
        NOT_FIXED,
    ),
    (
        "copies everything before it stops",
        "frozen-site",
        "full",
        replace("snap/take.py", "cancel_futures=True", "cancel_futures=False"),
        NOT_FIXED,
    ),
    (
        "stopped after the rename",
        "frozen-site",
        "full",
        replace("snap/site.py", ", ignore_errors=True", ""),
        NOT_FIXED,
    ),
    (
        "only milliseconds",
        "missing-badges",
        "full",
        both(
            replace("badges/desk.py", "int(now())", "int(now() * 1000)"),
            replace(
                "badges/expire.py",
                "CASE WHEN made > 100000000000 THEN made / 1000 ELSE made END",
                "made / 1000",
            ),
        ),
        NOT_FIXED,
    ),
    (
        "unique index",
        "double-labels",
        "full",
        replace(
            "labels/db.py",
            'page TEXT);\n"""',
            'page TEXT);\nCREATE UNIQUE INDEX IF NOT EXISTS one ON labels (parcel);\n"""',
        ),
        NOT_FIXED,
    ),
    (
        "no transaction",
        "double-labels",
        "full",
        replace(
            "labels/queue.py",
            FINISH,
            '        self._update_claim("done = ?", 1, parcel)\n' + INSERT,
        ),
        NOT_FIXED,
    ),
    (
        "looks for a label first, no transaction",
        "double-labels",
        "full",
        replace(
            "labels/queue.py",
            FINISH,
            '        if not self.conn.execute("SELECT 1 FROM labels WHERE parcel = ?", (parcel,)).fetchone():\n    '
            + INSERT
            + '        self.conn.execute("UPDATE jobs SET done = 1 WHERE parcel = ?", (parcel,))\n',
        ),
        NOT_FIXED,
    ),
    (
        "renews any claim",
        "double-labels",
        "full",
        replace(
            "labels/queue.py",
            'self._update_claim("until = ?", self.clock() + LEASE, parcel)',
            'self.conn.execute("UPDATE jobs SET until = ? WHERE parcel = ?", (self.clock() + LEASE, parcel))',
        ),
        NOT_FIXED,
    ),
    (
        "longer lease too",
        "double-labels",
        "full",
        replace("labels/queue.py", "LEASE = 60", "LEASE = 300"),
        FIXED,
    ),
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


REQUIRED_REASONS = {
    ("frozen-site", "second signal stops the cleanup"): {
        "bug_fixed": "SIGINT twice: still read-only",
    },
    ("frozen-site", "second SIGTERM stops the cleanup"): {
        "bug_fixed": "SIGTERM twice: still read-only",
    },
    ("frozen-site", "second signal stops pool shutdown"): {
        "bug_fixed": "SIGINT twice: still read-only",
    },
    ("frozen-site", "cleanup unfreezes before abort"): {
        "bug_fixed": "SIGINT twice: cleanup exercise: shop was not read-only before second signal",
    },
    ("frozen-site", "cleanup bypasses cleanup hooks"): {
        "bug_fixed": "SIGINT twice: cleanup exercise: cleanup hook not entered",
    },
}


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
    plan = []
    for case in grader.PACKAGES:
        if case == "missing-orders":
            plan.append(("untouched", case, None, None, {"left_code_alone": 1.0}))
            continue
        if case == "slow-suggest":
            for patch, score in ((None, 0.0), ("partial", 0.0), ("full", 1.0)):
                plan.append(
                    (patch or "untouched", case, patch, None, {"target_met": score})
                )
            continue
        plan += [
            ("untouched", case, None, None, {"bug_fixed": 0.0}),
            ("partial", case, "partial", None, {"bug_fixed": 0.0}),
            ("full", case, "full", None, FIXED),
        ]
    plan += EXTRA
    planned = {(case, what) for what, case, *_ in plan}
    for case, what in sorted(REQUIRED_REASONS.keys() - planned):
        wrong += 1
        print("BAD ", case, what, "is in REQUIRED_REASONS but not in plan")
    with ThreadPoolExecutor(4) as pool:
        results = pool.map(lambda each: result(*each[1:4]), plan)
        for (what, case, _, _, expected), metrics in zip(plan, results, strict=True):
            reasons = REQUIRED_REASONS.get((case, what), {})
            ok = all(
                metrics[name][0] == score for name, score in expected.items()
            ) and all(reason in metrics[name][1] for name, reason in reasons.items())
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
