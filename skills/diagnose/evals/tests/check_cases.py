#!/usr/bin/env python3
"""Check the eval cases without a model: python3 skills/diagnose/evals/tests/check_cases.py

The grader must reject the untouched repo and the partial fix, and accept the full fix.
"""

import subprocess
import sys
import tempfile
from pathlib import Path

EVALS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(EVALS))
sys.dont_write_bytecode = True
import grader  # noqa: E402


def result(case, patch=None):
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
    sys.exit(bool(wrong))


if __name__ == "__main__":
    main()
