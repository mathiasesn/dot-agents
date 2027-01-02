"""Offline tests for verification_changes.py and its workflow step.

Run: python3 -I scripts/test_verification_changes.py
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
REPORTER = REPO / "scripts" / "verification_changes.py"
WORKFLOW = REPO / ".github" / "workflows" / "check.yml"
HEADING = "## Verification and approval changes"
SECTIONS = ["Observations", "Changed expectations", "Files touched"]
STEP = "Report verification and approval changes"
UNAVAILABLE = "Report unavailable — inspect the PR diff"
BUDGET = 32768
LINKS = {"GITHUB_SERVER_URL": "https://github.com", "GITHUB_REPOSITORY": "octo/repo"}
BLOB = "https://github.com/octo/repo/blob"
UNKNOWN = ["Reason: unknown", "Previous check rerun: unknown"]
GONE = "previous invocation no longer found — verify replacement: "
TEXT = "text changed; behavioral effect unknown"

CHECKS = """#!/usr/bin/env bash
run_py() {
  if command -v uv >/dev/null; then
    uv run -q --no-project --python '>=3.11' python "$@"
  else
    python3 "$@"
  fi
}
ruff check .
shellcheck -x sync.sh
run_py scripts/test_sync.py
run_py -I scripts/test_gone.py
if command -v uv >/dev/null; then
  uv run -q --script skills/orchestrate/scripts/test_orch.py
fi
node skills/full-review/tests/fanout-harness.mjs workflows/full-review-fanout.js
if command -v skillevaluator >/dev/null; then
  if ! skillevaluator tier1 "$skill_dir" --no-llm; then exit 1; fi
fi
"""


def evals(*cases):
    return json.dumps({"skill_name": "demo", "evals": list(cases)}, indent=1).encode()


def entry(bullet, *details):
    return (bullet, sorted(details))


def linked(fork, head, path, field, old, new, new_path=None):
    return (f" · [before]({BLOB}/{fork}/{path}) `/evals/{old}/{field}`"
            f" · [after]({BLOB}/{head}/{new_path or path}) `/evals/{new}/{field}`")


def local(fork, head, path, field, old, new):
    return (f" · before {fork} `{path}` `/evals/{old}/{field}`"
            f" · after {head} `{path}` `/evals/{new}/{field}`")


class Repo(unittest.TestCase):
    """A disposable repository built with git plumbing, so any path bytes and modes work."""

    maxDiff = None

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / "home").mkdir()
        (self.tmp / "template").mkdir()
        # Built from scratch: no inherited GIT_* (a hook sets GIT_DIR) and no GITHUB_* from CI.
        self.env = {
            "PATH": os.pathsep.join([str(Path(sys.executable).parent), os.environ["PATH"]]),
            "HOME": str(self.tmp / "home"), "TMPDIR": str(self.tmp),
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
        }
        self.blobs = {}
        self.repo = self.new_repo("repo")

    def new_repo(self, name, *args):
        path = self.tmp / name
        self.git("init", "-q", f"--template={self.tmp / 'template'}", *args, str(path), cwd=self.tmp)
        return path

    def git(self, *args, cwd=None, data=None, env=None):
        r = subprocess.run(["git", *args], cwd=cwd or self.repo, env=env or self.env,
                           input=data, capture_output=True, check=False)
        if r.returncode:
            raise RuntimeError(f"fixture: git {args} failed: {r.stderr!r}")
        return r.stdout.decode(errors="replace").strip()

    def blob(self, data, repo):
        key = (repo, data)
        if key not in self.blobs:
            self.blobs[key] = self.git("hash-object", "-w", "--stdin", cwd=repo, data=data)
        return self.blobs[key]

    def commit(self, changes, *parents, repo=None):
        """Commit the first parent's tree plus changes: path -> content, (mode, content) or None."""
        repo = repo or self.repo
        env = {**self.env, "GIT_INDEX_FILE": str(self.tmp / "index")}
        self.git("read-tree", parents[0] if parents else "--empty", cwd=repo, env=env)
        info = b""
        for path, spec in changes.items():
            if spec is None:
                mode, sha = "0", "0" * len(parents[0])
            else:
                mode, data = spec if isinstance(spec, tuple) else ("100644", spec)
                sha = self.blob(data.encode() if isinstance(data, str) else data, repo)
            info += f"{mode} {sha}\t".encode() + os.fsencode(path) + b"\0"
        self.git("update-index", "-z", "--index-info", cwd=repo, env=env, data=info)
        tree = self.git("write-tree", cwd=repo, env=env)
        args = [a for p in parents for a in ("-p", p)]
        return self.git("commit-tree", tree, *args, "-m", "c", cwd=repo)

    def pair(self, old, new, repo=None):
        fork = self.commit(old, repo=repo)
        return fork, self.commit(new, fork, repo=repo)

    def event(self, body):
        path = self.tmp / "event.json"
        path.write_text(json.dumps({"pull_request": {"body": body}}))
        return {"GITHUB_EVENT_PATH": str(path)}

    def cli(self, *args, cwd=None, env=None):
        return subprocess.run([sys.executable, "-I", str(REPORTER), *args], cwd=cwd or self.repo,
                              env={**self.env, **(env or {})}, capture_output=True, check=False, timeout=120)

    def run_report(self, base, head, env=None):
        r = self.cli(base, head, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn(b"CANARY", r.stdout + r.stderr)
        self.assertLessEqual(len(r.stdout), BUDGET)
        return r.stdout.decode()

    def report(self, base, head, fork=None, env=None):
        return self.parse(self.run_report(base, head, env), fork or base, head)

    def parse(self, text, fork, head):
        """The report as {section: [(bullet, sorted details)]}; any line outside the contract fails."""
        self.assertEqual(set(re.findall(r"[^\x20-\x7e\n]", text)) - set("→·—"), set(), "unescaped output")
        lines = [line for line in text.split("\n") if line.strip()]
        self.assertEqual(lines[:2], [HEADING, f"Fork `{fork}` → head `{head}`."], text)
        if lines[2:] == ["No watched changes"]:
            return {}
        self.assertTrue(lines[2:], "neither rows nor 'No watched changes'")
        out, section, details = {}, None, None
        for line in lines[2:]:
            if line.startswith("### ") and line[4:] in SECTIONS and line[4:] not in out:
                section, details = line[4:], None
                out[section] = []
            elif m := re.fullmatch(r"\s*- ((?:Reason|Previous check rerun): .*)", line):
                self.assertEqual((section, out.get(section)), ("Changed expectations", []), line)
                out.setdefault("why", []).append(m[1])
            elif m := re.fullmatch(r"- ((?:added|deleted|modified|renamed|type changed|inputs changed) · .*)", line):
                self.assertIsNotNone(section, line)
                details = []
                out[section].append((m[1].replace("`/ · ", "/` · "), details))
            elif line.startswith("  - ") and details is not None:
                details.append(line[4:])
            elif m := re.fullmatch(r"(\d+) file\(s\) omitted\. Full list: `(.*)`", line):
                out["omitted"] = (int(m[1]), m[2])
                details = None
            else:
                self.fail(f"unexpected line: {line!r}")
        found = [name for name in out if name in SECTIONS]
        self.assertEqual(found, sorted(found, key=SECTIONS.index), "section order")
        for name in found:
            self.assertTrue(out[name], f"empty section {name}")
            for _, items in out[name]:
                items.sort()
        bullets = [b.split(" · ", 2)[2] for name in found for b, _ in out[name]]
        self.assertEqual(len(bullets), len(set(bullets)), "one bullet per file")
        return out

    def mixed(self):
        """Fork, a base-only change on main, a PR head, and the synthetic merge checked out as HEAD."""
        old_case = {"id": "CANARY-keep", "prompt": "p", "expected_skill": "CANARY-skill",
                    "expected_output": "CANARY old output"}
        other = {"id": "CANARY-two", "prompt": "p2"}
        fork = self.commit({
            "scripts/check.sh": CHECKS,
            "scripts/test_gone.py": "# gone CANARY\n",
            "skills/demo/evals/grader.py": "print('grade CANARY')\n",
            "skills/demo/evals/evals.json": evals(old_case, other),
            "skills/review-pr/SKILL.md": "# Review\nPost only after the user approves. CANARY\n",
            "skills/prs/scripts/test_prs.py": "# prs tests CANARY\nassert True\n",
            "instructions/REVIEW.md": "review rules\n",
            "src/app.py": "x = 1\n",
        })
        base_only = {"scripts/test_base_only.py": "# base only\n", "instructions/REVIEW.md": "new review rules\n"}
        base = self.commit({**base_only, "scripts/check.sh": CHECKS + "run_py scripts/test_base_only.py\n"}, fork)
        head_checks = CHECKS.replace("run_py -I scripts/test_gone.py\n", "")
        changes = {
            "scripts/check.sh": head_checks,
            "scripts/test_gone.py": None,
            "skills/demo/evals/grader.py": None,
            "skills/demo/evals/new grader.py": "print('grade CANARY')\n",
            "skills/demo/evals/evals.json": evals(
                {**old_case, "expected_skill": None, "expected_output": "CANARY new output"}, other),
            "skills/review-pr/SKILL.md": "# Review\nPost the review. CANARY\n",
            "skills/prs/scripts/test_prs.py": None,
            "tools/old prs.py": "# prs tests CANARY\nassert True\n",
            "src/app.py": "x = 2\n",
        }
        head = self.commit(changes, fork)
        merged = {**changes, "scripts/check.sh": head_checks + "run_py scripts/test_base_only.py\n"}
        merge = self.commit(merged, base, head)
        self.git("update-ref", "--no-deref", "HEAD", merge)
        self.git("reset", "-q", "--hard")
        return fork, base, head, merge

    def mixed_report(self, fork, head, why=UNKNOWN):
        path = "skills/demo/evals/evals.json"
        return {
            "Observations": [
                entry("modified · checks · `scripts/check.sh`", GONE + "`scripts/test_gone.py`"),
                entry("deleted · checks · `scripts/test_gone.py`"),
                entry("renamed · evaluations · `skills/demo/evals/grader.py` → `skills/demo/evals/new grader.py`"),
                entry("renamed · checks · `skills/prs/scripts/test_prs.py` → `tools/old prs.py`"),
            ],
            "why": why,
            "Changed expectations": [entry(
                f"modified · evaluations · `{path}`",
                "case 1 → 1 · `expected_skill`: invoke named skill → do not invoke"
                + linked(fork, head, path, "expected_skill", 0, 0),
                f"case 1 → 1 · `expected_output`: {TEXT}" + linked(fork, head, path, "expected_output", 0, 0),
            )],
            "Files touched": [entry("modified · approval · `skills/review-pr/SKILL.md`")],
        }


class ReporterTest(Repo):
    def setUp(self):
        self.assertTrue(REPORTER.is_file(), "reporter missing: scripts/verification_changes.py")
        super().setUp()

    def test_pr_range(self):
        fork, base, head, merge = self.mixed()
        expected = self.mixed_report(fork, head)
        out = self.run_report(base, head, LINKS)
        self.assertEqual(self.parse(out, fork, head), expected)
        self.assertEqual(self.run_report(base, head, LINKS), out, "not deterministic")

        # Inherited GIT_* must not point the reporter at another repository.
        other = self.new_repo("other")
        redirect = {"GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other),
                    "GIT_OBJECT_DIRECTORY": str(other / ".git" / "objects"),
                    "GIT_INDEX_FILE": str(other / "index")}
        self.assertEqual(self.report(base, head, fork, {**LINKS, **redirect}), expected)

        # Reversed arguments describe main's side instead, so the assertion above catches a swap.
        self.assertEqual(self.report(head, base, fork), {"Files touched": [
            entry("modified · approval · `instructions/REVIEW.md`"),
            entry("modified · checks · `scripts/check.sh`", "new invocation: `scripts/test_base_only.py`"),
            entry("added · checks · `scripts/test_base_only.py`"),
        ]})
        # So does the runner's HEAD (the synthetic merge): its merge base with main is main itself.
        self.assertEqual(self.git("rev-parse", "HEAD"), merge)
        self.assertNotEqual(self.run_report(base, merge, LINKS), out)

        # Lost checks by name, moves into watched paths, mode and type changes.
        fork, head = self.pair({
            "scripts/check.sh": CHECKS,
            "tools/helper.py": "# helper\nassert True\n",
            ".githooks/pre-commit": ("100755", "#!/bin/sh\n"),
            "commands/go.md": "go\n",
        }, {
            "scripts/check.sh": "run_py scripts/test_sync.py\nrun_py -I scripts/test_gone.py\n"
                                "run_py -I scripts/test_new.py --token CANARY\n",
            "tools/helper.py": None,
            "scripts/test_helper.py": "# helper\nassert True\n",
            ".githooks/pre-commit": "#!/bin/sh\n",
            "commands/go.md": ("120000", "CANARY-target"),
        })
        self.assertEqual(self.report(fork, head), {"Observations": [
            entry("modified · checks · `.githooks/pre-commit`", "executable bit removed"),
            entry("type changed · approval · `commands/go.md`"),
            entry("modified · checks · `scripts/check.sh`",
                  *(GONE + f"`{target}`" for target in (
                      "ruff", "shellcheck", "skillevaluator tier1",
                      "skills/orchestrate/scripts/test_orch.py",
                      "skills/full-review/tests/fanout-harness.mjs")),
                  "new invocation: `scripts/test_new.py`"),
            entry("renamed · checks · `tools/helper.py` → `scripts/test_helper.py`"),
        ]})

    def test_neutral_changes(self):
        def neutral(old, new, expected):
            fork, head = self.pair(old, new)
            text = self.run_report(fork, head)
            self.assertNotRegex(text, "(?i)weaken|relax|removed")
            self.assertEqual(self.parse(text, fork, head), expected)

        unwatched = [
            "README.md", "src/app.py", "docs/scripts/check.sh", "x/.github/workflows/y.yml",
            "scripts/sub/test_x.py", "skills/demo/scripts/nested/test_x.py", "scripts/testing.py",
            "workflows/other.js", "skills/diagnose/SKILL.md", "commands/sub/x.md",
            "agents/implementer.md", "instructions/RTK.md",
            "skills/orchestrate/references/sub/x.md", "skills/full-review/references/runner.Dockerfile",
            "vendor/evals/demo.json",
        ]
        watched = {
            "checks": [
                ".agents/skills/verify-dot-agents/verify.py", ".githooks/commit-msg",
                ".github/workflows/x.yml", "scripts/lint_repo.py", "scripts/test_sync.py",
                "scripts/verification_changes.py",
                "skills/demo/scripts/test_demo.py", "skills/full-review/tests/fanout-harness.mjs",
                "workflows/full-review-fanout.js",
                "ruff.toml",
                ".ruff.toml",
                "sub/ruff.toml", "scripts/a/.ruff.toml", "skills/demo/pyproject.toml", ".shellcheckrc",
                "scripts/shellcheckrc",
            ],
            "evaluations": [
                "evals/demo/config.yml", "evals/demo/grader.py", "skills/demo/evals/EVAL.md",
                "skills/demo/evals/tests/check_cases.py",
            ],
            "approval": [
                "agents/review-worker.md", "agents/reviewer.md", "commands/go.md", "instructions/AGENTS.md",
                "instructions/CLAUDE.md", "instructions/REVIEW.md", "scripts/git_identity_hook.py",
                "scripts/sync.py", "skills/demo/agents/openai.yaml", "skills/orchestrate/scripts/orch.py",
                "skills/address-review/scripts/round.py", "skills/review-pr/scripts/snapshot.py",
                "skills/prs/scripts/prs.py", "skills/review-pr/references/thread-checker.md",
                *(f"skills/{name}/SKILL.md" for name in (
                    "plan-task", "orchestrate", "full-review", "review-pr", "address-review",
                    "triage-findings", "prs")),
                "skills/orchestrate/scripts/orch.sh", "skills/plan-task/scripts/plan.py",
            ],
        }
        categories = {path: category for category, paths in watched.items() for path in paths}
        paths = [*unwatched, *categories]
        with self.subTest("unrelated implementation only"):
            neutral({p: f"old {p}\n" for p in unwatched}, {p: f"new {p}\n" for p in unwatched}, {})
        with self.subTest("ordinary touches"):
            neutral({p: f"old {p}\n" for p in paths}, {p: f"new {p}\n" for p in paths}, {"Files touched": [
                entry(f"modified · {categories[p]} · `{p}`") for p in sorted(categories)]})

        one = {"id": "a", "prompt": "p", "assertions": ["x", "y"]}
        two = {"id": "b", "prompt": "q", "expected_skill": None}
        with self.subTest("added coverage"):
            neutral(
                {"scripts/check.sh": "run_py scripts/test_sync.py\n", "evals/demo/evals.json": evals(one)},
                {"scripts/check.sh": "run_py scripts/test_sync.py\nrun_py scripts/test_new.py\n",
                 "scripts/test_new.py": "assert True\n", "evals/demo/evals.json": evals(one, two)},
                {"Files touched": [
                    entry("modified · evaluations · `evals/demo/evals.json`", "cases added: 1 (positions 2)"),
                    entry("modified · checks · `scripts/check.sh`", "new invocation: `scripts/test_new.py`"),
                    entry("added · checks · `scripts/test_new.py`"),
                ]})
        with self.subTest("reorder only"):
            neutral(
                {"scripts/check.sh": "ruff check .\nrun_py scripts/test_sync.py\n"
                                     "uv run -q --script skills/orchestrate/scripts/test_orch.py\n"
                                     "uv run -q --script skills/orchestrate/scripts/orch.py --help >/dev/null\n"
                                     "uv run --no-project python -I evals/ship-spec/tests/check_cases.py\n"
                                     "python3 scripts/test_a.py\npython3 scripts/test_b.py\n"
                                     "python3 scripts/test_c.py\npython3 scripts/test_d.py\n",
                 "evals/demo/evals.json": evals(one, two)},
                {"scripts/check.sh": "# moved\n\n  run_py scripts/test_sync.py\n  env -u VIRTUAL_ENV ruff check .\n"
                                     "  env -u VIRTUAL_ENV -u CONDA_PREFIX uv run -q --no-config --python \"$py\" --script skills/orchestrate/scripts/test_orch.py\n"
                                     "  env -u VIRTUAL_ENV -u CONDA_PREFIX uv run -q --directory / --no-config --script \"$PWD/skills/orchestrate/scripts/orch.py\" --help >/dev/null\n"
                                     "  env -u VIRTUAL_ENV -u CONDA_PREFIX uv run --offline --directory / --no-config --no-project --python \"$py\" python -I \"$PWD/evals/ship-spec/tests/check_cases.py\"\n"
                                     "  env -u A env -u B env --unset C python3 $PWD/scripts/test_a.py\n"
                                     "  env -i --ignore-environment - --unset=C FOO=1 python3 ${PWD}/scripts/test_b.py\n"
                                     "  env -- python3 \"${PWD}/scripts/test_c.py\"\n"
                                     "  uv run env -u FOO python3 scripts/test_d.py\n",
                 "evals/demo/evals.json": evals(two, one)},
                {"Files touched": [
                    entry("modified · evaluations · `evals/demo/evals.json`"),
                    entry("modified · checks · `scripts/check.sh`"),
                ]})
        with self.subTest("corrected test"):
            neutral({"scripts/test_sync.py": "assert 1 == 2  # CANARY\n"},
                    {"scripts/test_sync.py": "assert 2 == 2  # CANARY\n"},
                    {"Files touched": [entry("modified · checks · `scripts/test_sync.py`")]})
        with self.subTest("dataset inputs"):
            inputs = "skills/demo/evals/files/"
            fake = [inputs + name for name in (".github/workflows/check.yml", "SKILL.md", "scripts/check.sh")]
            neutral(
                {**{p: f"old {p}\n" for p in fake}, inputs + "CANARY-a": "moved CANARY\n"},
                {**{p: f"new {p}\n" for p in fake}, inputs + "CANARY-a": None, inputs + "CANARY-b": "moved CANARY\n",
                 "evals/other/files/CANARY.txt": "CANARY\n", "evals/other/config.yml": "a: 1\n"},
                {"Files touched": [
                    entry("inputs changed · evaluations · `evals/other/` · 1 file(s)"),
                    entry("added · evaluations · `evals/other/config.yml`"),
                    entry("inputs changed · evaluations · `skills/demo/evals/` · 4 file(s)"),
                ]})

    def test_expectations(self):
        out_, skill, many = "expected_output", "expected_skill", "assertions"
        # (old fields, new fields, field, description); None as field: nothing to report.
        rows = [
            ({}, {out_: None}, out_, "absent → null"),
            ({out_: None}, {out_: "CANARY"}, out_, "null → text"),
            ({out_: "CANARY"}, {}, out_, "text → absent"),
            ({"expected_script": "CANARY a"}, {"expected_script": "CANARY b"}, "expected_script", TEXT),
            ({skill: "CANARY-a"}, {skill: "CANARY-b"}, skill, "invoke named skill → invoke a different named skill"),
            ({skill: None}, {}, skill, "do not invoke → absent"),
            ({}, {skill: "CANARY"}, skill, "absent → invoke named skill"),
            ({"acceptable_skills": ["CANARY", "b"]}, {"acceptable_skills": ["CANARY", "c"]},
             "acceptable_skills", "2 → 2 (1 removed, 1 added)"),
            ({many: ["CANARY", "b", "c"]}, {many: ["CANARY", "b"]}, many, "3 → 2 (1 removed)"),
            ({many: ["a", "b"]}, {many: ["a", "b", "CANARY"]}, many, "2 → 3 (1 added)"),
            ({many: ["a", "a", "b"]}, {many: ["a", "b", "b"]}, many, "3 → 3 (1 removed, 1 added)"),
            ({many: ["CANARY", "b"]}, {many: ["b", "CANARY"]}, many, "reordered"),
            ({many: None}, {}, many, "null → absent"),
            ({many: "CANARY a"}, {many: "CANARY b"}, many, TEXT),
            ({"prompt": "CANARY a"}, {"prompt": "CANARY b"}, None, None),
            ({out_: "same"}, {out_: "same"}, None, None),
        ]
        old = [{"id": f"CANARY-{i}", **row[0]} for i, row in enumerate(rows)]
        new = [{"id": f"CANARY-{i}", **row[1]} for i, row in enumerate(rows)]
        old.append({"id": "CANARY-dropped", out_: "CANARY"})
        new = [{"id": "CANARY-fresh"}, *reversed(new)]
        # A directory name that needs escaping in the bullet and percent-encoding in the link.
        path = "skills/a é)(/evals/evals.json"
        shown, url = r"skills/a \xc3\xa9)(/evals/evals.json", "skills/a%20%C3%A9%29%28/evals/evals.json"
        fork, head = self.pair({path: evals(*old)}, {path: evals(*new)})

        def expected(locator, target):
            details = ["cases added: 1 (positions 1)", "cases removed: 1 (positions 17)"]
            for i, (_, _, field, text) in enumerate(rows):
                if field:
                    # old position i + 1; reversed behind one new case, it is now 17 - i
                    details.append(f"case {i + 1} → {17 - i} · `{field}`: {text}"
                                   + locator(fork, head, target, field, i, 16 - i))
            return {"why": UNKNOWN, "Changed expectations": [
                entry(f"modified · evaluations · `{shown}`", *details)]}

        self.assertEqual(self.report(fork, head, env=LINKS), expected(linked, url))
        for env in ({}, {"GITHUB_SERVER_URL": "https://github.com"}, {"GITHUB_REPOSITORY": "octo/repo"},
                    {**LINKS, "GITHUB_SERVER_URL": "javascript:alert(1)//CANARY"},
                    {**LINKS, "GITHUB_REPOSITORY": "octo/repo) [CANARY](https://evil.invalid"}):
            with self.subTest(env=env):
                self.assertEqual(self.report(fork, head, env=env), expected(local, shown))

        with self.subTest("renamed dataset"):
            case = {"id": "a", "prompt": "long unchanged prompt " * 40, skill: "x"}
            fork2, head2 = self.pair(
                {"evals/old name/evals.json": evals(case)},
                {"evals/old name/evals.json": None, "evals/new name/evals.json": evals({**case, skill: None})})
            self.assertEqual(self.report(fork2, head2, env=LINKS), {"why": UNKNOWN, "Changed expectations": [entry(
                "renamed · evaluations · `evals/old name/evals.json` → `evals/new name/evals.json`",
                "case 1 → 1 · `expected_skill`: invoke named skill → do not invoke"
                + linked(fork2, head2, "evals/old%20name/evals.json", skill, 0, 0, "evals/new%20name/evals.json"))]})

        # A removed case alone is a changed expectation, and carries the author's reason.
        data = "evals/demo/evals.json"
        fork, head = self.pair({data: evals({"id": "a"}, {"id": "b"})}, {data: evals({"id": "a"})})

        def why(env):
            out = self.report(fork, head, env=env)
            self.assertEqual(out["Changed expectations"], [
                entry(f"modified · evaluations · `{data}`", "cases removed: 1 (positions 2)")])
            return out["why"]

        def said(reason, rerun):
            mark = " (author-reported, PR-wide)"
            return [f"Reason: {reason}{mark}", f"Previous check rerun: {rerun}{mark}"]

        good = "Verification change: reason=test-correction; previous-check=rerun-passed"
        bodies = [
            (good, said("test correction", "passed")),
            ("Verification change: reason=requirement-change; previous-check=rerun-failed  \r\n\r\nCANARY\r\n",
             said("requirement change", "failed")),
            ("Verification change: reason=coverage-expansion; previous-check=not-rerun\nb",
             said("coverage expansion", "not rerun")),
            ("Verification change: reason=test-correction; previous-check=unknown", said("test correction", "unknown")),
            (f"<!--\n{good}\n-->", UNKNOWN),
            (f"<!--\n{good}", UNKNOWN),
            (f"```text\r\n{good}\r\n```\r\n", UNKNOWN),
            (f"~~~\n{good}\n```\n~~~", UNKNOWN),
            (f"```\n{good}", UNKNOWN),
            (f"    {good}", UNKNOWN),
            (f"\t{good}", UNKNOWN),
            (f"<!-- {good} -->\n```\n{good}\n```\n{good}", UNKNOWN),
            (f"- ```\n  {good}\n  ```", UNKNOWN),
            (f"1. ~~~\n   {good}\n   ~~~", UNKNOWN),
            (f"a <!--\n{good}\n-->", UNKNOWN),
            (f"- a\n\n      {good}", UNKNOWN),
            # Only the first line counts: anything above the line could hide it.
            *((f"{before}{good}", UNKNOWN) for before in (
                "a\n", "a\n\n", "\n", "  ",
                "Ignores `<!--` text.\n\n", "a <!-- b\n\n", "- ```\n  code\n  ```\n\n",
                "> ```\n> code\n> ```\n", "```sh\n<!--\n<a\n```\n", "<!-- a -->\n", "- a\n  ", "## Evidence\n\n",
                "<details>\n\n", "1. ```\n   code\n   ```\n   ")),
            *((f"{before}{good}{after}", UNKNOWN) for before, after in (
                ("- ```\n  code\n", ""), ("> ```\n> code\n", ""), ("- a\n\n    ", ""),
                ("1. a\n   - b\n\n     ", ""), ("Evidence\n    ", ""),
                ("```\n> ```\n", "\n```"), ("```\n    ```\n", "\n```"), ("````\n```\n", "\n````"),
                ("```\n~~~\n", "\n```"), ("```\n``` a\n", "\n```"),
                ("a\n    ```\n```\n", "\n```"), ("a\n54. ```\n```\n", "\n```"), ("-\t```\n  ", "\n  ```"),
                ("- ```\n\na\n  ```\n  ", "\n  ```"), ("> ```\n\n```\n", "\n```"),
                ("<!--\n```\n-->\n```\n", "\n```"), ("<div>\n```\n</div>\n\n```\n", "\n```"),
                ("<!-- a --> <!-- b\n", "\n-->"), ("a <!-- b\nc --> d <!-- e\n", "\n-->"), ("a <!--\n\nb\n", "\n-->"),
                ("- <!--\n  ", ""), ("---\n    ", ""), ("Title\n===\n    ", ""), ("* * *\n\n      ", ""),
                ("Evidence\n\t\n    ", ""), ("a \\`<!-- b\\`\n", "\n-->"), ("<?\n\n", "\n?>"), ("<!A\n\n", "\n>"),
                ('a <a title="\n', '\n">b</a>'), ('[a]: /b "\n', '\n"'), ("", " <!-- a -->"),
                ("</details>\n```\na\n\nb\n```\n", ""), ('[a](/b "\n', '\n")'), ("![a\n", "\n](/b)"),
                ('- [a]: /b "\n', '\n"'), ("- <?\n\n  ", "\n  ?>"), ("a <?\n", "\n?>"),
                ('- <!--\n[a]: /b "\n-->\n', '\n"'), ("<details>\n<summary>a</summary> <!-- b\n\n", "\n\n</details>"),
                ('<div title="\n\n', ""))),
            (None, UNKNOWN),
            ("", UNKNOWN),
            ("CANARY", UNKNOWN),
            ("Verification change: reason=CANARY; previous-check=rerun-passed", UNKNOWN),
            ("Verification change: reason=test-correction; previous-check=CANARY", UNKNOWN),
            ("Verification change: reason=test-correction", UNKNOWN),
            (good.lower(), UNKNOWN),
            (good + " CANARY", UNKNOWN),
            ("see " + good, UNKNOWN),
            (f"{good}\n{good}", UNKNOWN),
            (f"{good}\nVerification change: reason=requirement-change; previous-check=not-rerun", UNKNOWN),
            (f"{good}\nVerification change: CANARY", UNKNOWN),
            (f"{good}\n\nSee <https://example.com>\n  Verification change: reason=requirement-change; "
             "previous-check=rerun-failed", UNKNOWN),
            (f"{good}\n\na\rVerification change: CANARY", UNKNOWN),
        ]
        for body, lines in bodies:
            with self.subTest(body=body):
                self.assertEqual(why(self.event(body)), lines)
        event = self.tmp / "event.json"
        for raw in (b"{CANARY", b"\xff", b"[]", b"{}", b'{"pull_request": null}', b'{"pull_request": {"body": 1}}', None):
            with self.subTest(event=raw):
                event.unlink(missing_ok=True)
                if raw is not None:
                    event.write_bytes(raw)
                self.assertEqual(why({"GITHUB_EVENT_PATH": str(event)}), UNKNOWN)

    def test_untrusted_data(self):
        with self.subTest("hostile file names"):
            # in path-byte order: (name, as shown)
            names = [
                (b"\x1b[31m::error::\t", r"\x1b[31m::error::\x09"),
                (b"<img>&", r"\x3cimg\x3e\x26"),
                (b"`tick`", r"\x60tick\x60"),
                (b"a|b", r"a\x7cb"),
                (b"back\\slash", r"back\x5cslash"),
                (b"nl\n## forged\r", r"nl\x0a## forged\x0d"),
                (b"\xc3\xa9\xe2\x80\xae", r"\xc3\xa9\xe2\x80\xae"),
                (b"\xff", r"\xff"),
            ]
            moved = b"scripts/test_zz old.py"
            fork, head = self.pair(
                {moved: "moved\n"},
                {**{b"scripts/test_" + name + b".py": f"CANARY {i}\n" for i, (name, _) in enumerate(names)},
                 moved: None, b"scripts/test_zz|new.py": "moved\n"})
            self.assertEqual(self.report(fork, head), {
                "Observations": [entry(r"renamed · checks · `scripts/test_zz old.py` → `scripts/test_zz\x7cnew.py`")],
                "Files touched": [entry(f"added · checks · `scripts/test_{text}.py`") for _, text in names],
            })

        def details(fork, head, env=None):
            out = self.report(fork, head, env=env)
            return {bullet: items for name in SECTIONS for bullet, items in out.get(name, [])}

        case = {"id": "CANARY", "expected_output": "CANARY old"}
        new = {**case, "expected_output": "CANARY new"}
        good = evals(case)
        bad = {
            "invalid": b'{"evals": [CANARY',
            "dupkey": b'{"evals": [{"id": "a", "id": "b", "expected_output": "CANARY"}]}',
            "nan": b'{"evals": [{"id": "a", "expected_output": NaN, "prompt": "CANARY"}]}',
            "noid": evals({"expected_output": "CANARY"}),
            "dupid": evals(new, new),
            "intid": evals({**new, "id": 1}),
            "toplist": json.dumps([new]).encode(),
            "notlist": b'{"evals": {"CANARY": 1}}',
            "notcase": b'{"evals": ["CANARY"]}',
            "deep": b"[" * 100_000,
            "nul": evals(new) + b"\0",
            "latin1": evals(new).replace(b"CANARY new", b"CANARY \xe9"),
            "large": evals({**new, "prompt": "x" * 2_000_000}),
        }
        with self.subTest("unreadable expectations"):
            paths = {name: f"evals/{name}/evals.json" for name in bad}
            fork, head = self.pair(dict.fromkeys(paths.values(), good), {paths[n]: data for n, data in bad.items()})
            self.assertEqual(details(fork, head), {
                f"modified · evaluations · `{p}`": ["details unavailable"] for p in paths.values()})
        for name, data in {"binary": b"run_py a.py\n\0CANARY", "large": "# CANARY\n" * 300_000}.items():
            with self.subTest("unreadable check.sh", kind=name):
                fork, head = self.pair({"scripts/check.sh": "run_py a.py\n"}, {"scripts/check.sh": data})
                self.assertEqual(details(fork, head), {
                    "modified · checks · `scripts/check.sh`": ["details unavailable"]})

        with self.subTest("symlinked evals.json"):
            outside = self.tmp / "outside.json"
            outside.write_bytes(evals(new))
            link = ("120000", str(outside))
            fork, head = self.pair(
                {"evals/a/evals.json": good, "evals/b/evals.json": ("120000", "CANARY")},
                {"evals/a/evals.json": link, "evals/b/evals.json": link})
            self.assertEqual(details(fork, head), {
                "type changed · evaluations · `evals/a/evals.json`": ["details unavailable"],
                "modified · evaluations · `evals/b/evals.json`": ["details unavailable"]})

        with self.subTest("nothing runs and nothing changes"):
            marker = self.tmp / "marker"
            code = f"#!/bin/sh\n# CANARY\ntouch '{marker}'\n"
            python = f"open({str(marker)!r}, 'w')  # CANARY\n"
            tracked = ["evals/demo/grader.py", "scripts/check.sh", "scripts/test_evil.py", ".githooks/pre-commit"]
            files = {p: ("100755", python if p.endswith(".py") else code) for p in tracked}
            fork, head = self.pair(
                {".gitattributes": "* diff=evil\n", **dict.fromkeys(tracked, "old\n")}, files)
            self.git("update-ref", "--no-deref", "HEAD", head)
            self.git("reset", "-q", "--hard")
            script = self.tmp / "evil.sh"
            script.write_text(code)
            script.chmod(0o755)
            for key in ("diff.external", "diff.evil.textconv", "diff.evil.command", "core.fsmonitor"):
                self.git("config", key, str(script))
            body = "## forged CANARY\n::add-mask::CANARY\n<script>CANARY</script>"
            env = self.event(body)

            def snapshot():
                return {p: (p.lstat().st_mode, p.read_bytes()) for p in self.tmp.rglob("*") if p.is_file()}

            before = snapshot()
            self.assertEqual(len(details(fork, head, env)), len(tracked))
            self.assertFalse(marker.exists(), "repository content was executed")
            self.assertEqual(snapshot(), before)

    def test_review_round_1(self):
        check, data, moved = "scripts/check.sh", "evals/a/evals.json", "same content\n" * 5
        modified = f"modified · checks · `{check}`"
        rows = [  # (name, old tree, new tree, report)
            ("symlinked check.sh", {check: "run_py a.py\n"}, {check: ("120000", "run_py CANARY.py")},
             {"Observations": [entry(f"type changed · checks · `{check}`", "details unavailable")]}),
            ("rename across categories", {"scripts/test_x.py": moved},
             {"scripts/test_x.py": None, "commands/x.md": moved},
             {"Observations": [entry("renamed · approval · `scripts/test_x.py` → `commands/x.md`")]}),
            ("deleted", {check: "run_py a.py\n", data: evals({"id": "a"})}, {check: None, data: None},
             {"Observations": [entry(f"deleted · evaluations · `{data}`"), entry(f"deleted · checks · `{check}`")]}),
        ]
        rows.append(("commented-out call", {check: "run_py a.py\n"}, {check: "uv run true # python3 a.py\n"},
                     {"Observations": [entry(modified, GONE + "`a.py`")]}))
        for end in (";#", "|#", "&&#", "; echo"):
            for call in ("python3", "--script"):
                rows.append((f"uv run ends at {end} before {call}", {check: "run_py a.py\n"},
                             {check: f"uv run true{end} {call} a.py\n"},
                             {"Observations": [entry(modified, GONE + "`a.py`")]}))
        rows.append(("uv option values", {check: "uv run -q --script a.py\n"},
                     {check: "uv run -q --python 3.12 --with pyyaml --script a.py\n"},
                     {"Files touched": [entry(modified)]}))
        marker = "uv run -q --with 'tomli; python_version < \"3.11\"'"
        for call in (f"{marker} python3 a.py", f"{marker} --script a.py", "python3.11 -I a.py", "python3 -W error a.py",
                     "run_py a.py>/dev/null", "run_py 2>/dev/null a.py", "(run_py a.py)",
                     "uv run --with-requirements r.py --script a.py", "uv run --env-file e.js python -IW error a.py",
                     "node --import ./hook.mjs a.py", "node --test --test-reporter spec --env-file e.js a.py",
                     "run_py $FLAGS a.py", 'python3 "${flags[@]}" a.py', "uv run -qp 3.11 --script a.py",
                     'uv run --python "$version" a.py', 'run_py "$@" a.py',
                     "if ! python3 a.py; then exit 1; fi", 'python3 "a.py"', "uv run --with x#y python a.py"):
            rows += [(f"still called: {call}", {check: "python3 a.py\n"}, {check: call + "\n"},
                      {"Files touched": [entry(modified)]}),
                     (f"call removed: {call}", {check: call + "\n"}, {check: "true\n"},
                      {"Observations": [entry(modified, GONE + "`a.py`")]})]
        rows.append(("a script as an argument of another one", {check: "uv run -q --script a.py\n"},
                     {check: "uv run -q other.py --script a.py\n"},
                     {"Observations": [entry(modified, GONE + "`a.py`", "new invocation: `other.py`")]}))
        for call in ("python3 -m py_compile a.py", "python3 -Im pytest a.py", "python3 -c pass a.py", "python3 - a.py",
                     "uv run ruff check a.py", "uv run -m pytest a.py", "uv run true --script a.py", "node -e 1 a.py",
                     "uv run -q ; python3 a.py", "uv run -qm a.py",
                     "env -0 python3 a.py", "env -C /tmp python3 a.py", "env -u FOO",
                     'python3 "$script" a.py', 'uv run "${tool}" a.py'):
            rows.append((f"only an argument: {call}", {check: "run_py a.py\n"}, {check: call + "\n"},
                         {"Observations": [entry(modified, GONE + "`a.py`")]}))
        broken = "evals/b/evals.json"
        rows.append(("unreadable files are observations", {check: "run_py a.py\n", broken: evals({"id": "a"})},
                     {check: b"true # \xff\n", broken: "{"},
                     {"Observations": [entry(f"modified · evaluations · `{broken}`", "details unavailable"),
                                       entry(modified, "details unavailable")]}))
        target = "evals/ship-spec/tests/check_cases.py"
        for call in ("uv run --offline --no-config --no-project --python '>=3.11' python -I", "python3 -I"):
            without, having = {check: "true\n"}, {check: f"true\n  {call} {target} --token CANARY\n"}
            rows += [
                (f"added: {call}", without, having,
                 {"Files touched": [entry(modified, f"new invocation: `{target}`")]}),
                (f"removed: {call}", having, without, {"Observations": [entry(modified, GONE + f"`{target}`")]}),
            ]
        for name, old, new, expected in rows:
            with self.subTest(name):
                self.assertEqual(self.report(*self.pair(old, new)), expected)

        with self.subTest("equal in Python, different as JSON"):
            field = "expected_output"
            fork, head = self.pair(
                {data: evals({"id": "a", field: 1}, {"id": "b", field: 1})},
                {data: evals({"id": "a", field: True}, {"id": "b", field: 1.0})})
            self.assertEqual(self.report(fork, head), {"why": UNKNOWN, "Changed expectations": [entry(
                f"modified · evaluations · `{data}`",
                *(f"case {n} → {n} · `{field}`: {TEXT}" + local(fork, head, data, field, n - 1, n - 1)
                  for n in (1, 2)))]})

        with self.subTest("replacement ref"):
            fork, head = self.pair({check: "run_py a.py\n"}, {check: "run_py b.py\n"})
            self.git("replace", self.git("rev-parse", f"{head}:{check}"), self.git("rev-parse", f"{fork}:{check}"))
            self.assertEqual(self.report(fork, head), {"Observations": [
                entry(modified, GONE + "`a.py`", "new invocation: `b.py`")]})

    def test_unavailable(self):
        root = self.commit({"a": "1\n"})
        fork = self.commit({"scripts/test_a.py": "1\n"}, root)
        head = self.commit({"scripts/test_a.py": "2\n"}, fork)
        touched = {"Files touched": [entry("modified · checks · `scripts/test_a.py`")]}
        self.assertEqual(self.report(fork, head), touched)

        def unavailable(*args, **kwargs):
            r = self.cli(*args, **kwargs)
            self.assertNotEqual(r.returncode, 0, r.stdout)
            self.assertEqual(r.stdout, b"")
            self.assertEqual(len(r.stderr.strip().splitlines()), 1, r.stderr)
            self.assertNotRegex(r.stderr.decode(), "Traceback|fatal|CANARY")

        blob = self.git("rev-parse", f"{head}:scripts/test_a.py")
        tree = self.git("rev-parse", f"{head}^{{tree}}")
        self.git("tag", "-a", "-m", "t", "v1", head)
        tag = self.git("rev-parse", "v1")
        self.git("update-ref", "refs/heads/CANARY", head)
        orphan = self.commit({"b": "1\n"})
        left = self.commit({"l": "1\n"}, root)
        right = self.commit({"r": "1\n"}, root)
        crossed = (self.commit({"r": "1\n"}, left, right), self.commit({"l": "1\n"}, right, left))
        bad = [
            (), (fork,), (fork, head, head), (fork[:7], head), (fork, head[:39]), (fork.upper(), head),
            (fork, head.upper()), ("", head), (fork, "HEAD"), ("CANARY", head), (f"{head}~1", head),
            (fork + "\n", head), ("--output=CANARY", head), ("0" * 40, head), (fork, "f" * 40),
            (blob, head), (fork, tree), (fork, tag),
            (orphan, head), crossed,
        ]
        for args in bad:
            with self.subTest(args=args):
                unavailable(*args)

        self.git("update-ref", "refs/heads/pr", head)
        self.git("symbolic-ref", "HEAD", "refs/heads/pr")
        for depth in (1, 2):  # 1: the fork is missing; 2: both commits are there, but the clone is shallow
            with self.subTest(shallow_depth=depth):
                clone = self.tmp / f"shallow{depth}"
                self.git("clone", "-q", "--no-checkout", f"--template={self.tmp / 'template'}", "--branch", "pr",
                         "--depth", str(depth), self.repo.as_uri(), str(clone), cwd=self.tmp)
                unavailable(fork, head, cwd=clone)
        with self.subTest("not a repository"):
            unavailable(fork, head, cwd=self.tmp / "home")
        with self.subTest("no git"):
            unavailable(fork, head, env={"PATH": str(self.tmp / "home")})
        with self.subTest("sha256 repository"):
            repo = self.new_repo("sha256", "--object-format=sha256")
            a, b = self.pair({"scripts/test_a.py": "1\n"}, {"scripts/test_a.py": "2\n"}, repo=repo)
            self.assertEqual(len(a), 64)
            r = self.cli(a, b, cwd=repo)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(self.parse(r.stdout.decode(), a, b), touched)
            unavailable(a[:40], b[:40], cwd=repo)
        with self.subTest("git failure"):
            (self.repo / ".git" / "objects" / tree[:2] / tree[2:]).unlink()
            unavailable(fork, head)

    def test_budget(self):
        with self.subTest("too many files"):
            paths = [f"scripts/test_{i:03}_{'x' * 80}.py" for i in range(500)]
            fork, head = self.pair({"a": "1\n"}, dict.fromkeys(paths, "assert True\n"))
            text = self.run_report(fork, head)
            out = self.parse(text, fork, head)
            shown = out["Files touched"]
            self.assertGreater(len(shown), 100, "most of the budget should be used")
            self.assertEqual(shown, [entry(f"added · checks · `{p}`") for p in paths[:len(shown)]])
            command = f"git diff --name-status -M {fork} {head}"
            self.assertEqual(out["omitted"], (500 - len(shown), command))
            self.assertTrue(text.rstrip().endswith(f"`{command}`"), "the omitted line comes last")
        with self.subTest("one huge entry"):
            path = "evals/demo/evals.json"
            fork, head = self.pair(
                {path: evals(*({"id": str(i), "expected_output": "a"} for i in range(500)))},
                {path: evals(*({"id": str(i), "expected_output": "b"} for i in range(500)))})
            text = self.run_report(fork, head, LINKS)
            out = self.parse(text, fork, head)
            (bullet, items), = out["Changed expectations"]
            self.assertEqual(bullet, f"modified · evaluations · `{path}`")
            self.assertTrue(any(item.startswith("case ") for item in items))
            self.assertTrue(text.rstrip().endswith("\n  - details omitted"), text[-300:])
            self.assertNotIn("omitted", out)

        long = [f"scripts/test_{i:03}_{'x' * 80}.py" for i in range(500)]
        with self.subTest("a huge entry leaves the later bullets"):
            path = "evals/demo/evals.json"
            others = {
                ".githooks/pre-commit": "checks", "commands/a.md": "approval", "commands/b.md": "approval",
                "instructions/AGENTS.md": "approval", "instructions/CLAUDE.md": "approval",
                "instructions/REVIEW.md": "approval", "scripts/check.sh": "checks", "scripts/sync.py": "approval",
                "scripts/test_a.py": "checks", "scripts/x_hook.py": "approval",
                "skills/orchestrate/SKILL.md": "approval", "skills/plan-task/SKILL.md": "approval",
                "skills/prs/SKILL.md": "approval", "skills/review-pr/SKILL.md": "approval",
            }

            def tree(value):
                cases = ({"id": str(i), "expected_output": value, "assertions": [value]} for i in range(60))
                return {path: evals(*cases), **dict.fromkeys(others, value + "\n")}

            fork, head = self.pair(tree("a"), tree("b"))
            text = self.run_report(fork, head, LINKS)
            out = self.parse(text, fork, head)
            self.assertEqual(out.get("Files touched"), [
                entry(f"modified · {category} · `{p}`") for p, category in sorted(others.items())])
            self.assertRegex(text, r"\n  - details omitted\n+### Files touched\n")
            self.assertNotIn("omitted", out)
        for datasets, scripts in ((20, 14), (1, 400), (1, 600)):
            with self.subTest("every file is listed when the bullets fit", datasets=datasets, scripts=scripts):
                large = [f"evals/{i:02}/evals.json" for i in range(datasets)]
                small = [f"scripts/test_{i:03}.py" for i in range(scripts)]

                def tree(value):
                    data = evals(*({"id": str(i), "expected_output": value} for i in range(150)))  # noqa: B023
                    return {**dict.fromkeys(large, data), **dict.fromkeys(small, value + "\n")}  # noqa: B023

                fork, head = self.pair(tree("a"), tree("b"))
                out = self.report(fork, head, env=LINKS)
                self.assertNotIn("omitted", out)
                self.assertEqual([bullet for bullet, _ in out["Changed expectations"]],
                                 [f"modified · evaluations · `{p}`" for p in large])
                self.assertEqual(out["Files touched"], [entry(f"modified · checks · `{p}`") for p in small])
        with self.subTest("details use the room that earlier files left"):
            gone = [f"scripts/test_{i:03}{'x' * 30}.py" for i in range(250)]
            path = "evals/demo/evals.json"
            fork, head = self.pair(
                {path: evals(*({"id": str(i), "expected_output": "a"} for i in range(20))), **dict.fromkeys(gone, "a\n")},
                {path: evals(*({"id": str(i), "expected_output": "b"} for i in range(20))), **dict.fromkeys(gone)})
            out = self.report(fork, head)
            self.assertEqual(len(out["Observations"]), 250)
            self.assertEqual([len(items) for _, items in out["Changed expectations"]], [20])
        for pad in range(0, 80, 20):  # the cut line is 20 bytes, so one of these needs its last byte
            with self.subTest("room for the cut line", pad=pad):
                later = f"scripts/test_{'x' * pad}.py"
                calls = "".join(f"run_py {i:03}.py\n" for i in range(600))
                fork, head = self.pair({"scripts/check.sh": calls, later: "a\n"}, {"scripts/check.sh": "true\n", later: "b\n"})
                out = self.report(fork, head)
                self.assertNotIn("omitted", out)
                self.assertIn("details omitted", out["Observations"][0][1])
                self.assertEqual(out["Files touched"], [entry(f"modified · checks · `{later}`")])
        with self.subTest("the whole budget is used before a file is omitted"):
            paths = [f"scripts/test_{i:03}{'x' * 20}.py" for i in range(491)]  # a report of 32564 bytes
            fork, head = self.pair(dict.fromkeys(paths, "a\n"), dict.fromkeys(paths, "b\n"))
            self.assertEqual(self.report(fork, head), {"Files touched": [
                entry(f"modified · checks · `{p}`") for p in paths]})
        with self.subTest("too many files keep a missing invocation"):
            fork, head = self.pair({"scripts/check.sh": "run_py scripts/test_gone.py\n"},
                                   {"scripts/check.sh": "true\n", **dict.fromkeys(long, "assert True\n")})
            out = self.report(fork, head)
            self.assertEqual(out["Observations"], [
                entry("modified · checks · `scripts/check.sh`", GONE + "`scripts/test_gone.py`")])
            shown = out["Files touched"]
            self.assertGreater(len(shown), 100)
            self.assertEqual(shown, [entry(f"added · checks · `{p}`") for p in long[:len(shown)]])
            self.assertEqual(out["omitted"], (500 - len(shown), f"git diff --name-status -M {fork} {head}"))

        # After the long names: one short file, then 7 dataset inputs in one bullet.
        inputs = [f"skills/z/evals/files/{i}" for i in range(7)]
        fork, head = self.pair({"a": "1\n"}, dict.fromkeys([*long, "scripts/test_z.py", *inputs], "x\n"))
        out = self.report(fork, head)
        shown = out["Files touched"]
        with self.subTest("nothing after the first dropped entry"):
            self.assertEqual(shown, [entry(f"added · checks · `{p}`") for p in long[:len(shown)]])
        with self.subTest("dropped inputs count every file"):
            self.assertEqual(out["omitted"][0], 508 - len(shown))


class WorkflowTest(Repo):
    def test_workflow_step(self):
        workflow = WORKFLOW.read_text()
        chunks = re.split(r"(?m)^(?= {6}- )", workflow)
        found = [i for i, chunk in enumerate(chunks)
                 if re.search(rf"(?m)^ {{6}}[- ] name: {re.escape(STEP)}$", chunk)]
        self.assertEqual(len(found), 1, "workflow step missing: " + STEP)
        step = chunks[found[0]]

        # Immediately after Python setup, so before any package installation or PR test.
        self.assertIn("uses: actions/setup-python@", chunks[found[0] - 1])
        self.assertNotRegex("".join(chunks[:found[0]]), r"(pip|uv tool|npm) install|check\.sh")
        for line in (
            "if: github.event_name == 'pull_request'",
            "continue-on-error: true",
            "BASE_SHA: ${{ github.event.pull_request.base.sha }}",
            "HEAD_SHA: ${{ github.event.pull_request.head.sha }}",
        ):
            self.assertRegex(step, rf"(?m)^ +(- )?{re.escape(line)}$")
        self.assertNotRegex(step, r"secrets\.|github\.token|GH_TOKEN|GITHUB_TOKEN")
        self.assertRegex(workflow, r"(?m)^ *permissions:\n +contents: read$")
        self.assertNotRegex(workflow, r"(?m):\s*write(-all)?$|pull_request_target|secrets\.|^ +ref:")
        self.assertRegex(workflow, r"(?m)^ +persist-credentials: false$")
        # An expression needs '0' as a string: a numeric 0 is falsy in "a && 0 || 1".
        self.assertRegex(workflow, r"(?m)^ +fetch-depth: (0|\$\{\{ github\.event_name == 'pull_request' && '0' \|\| '?1'? \}\})$")

        block = re.search(r"(?m)^( +)run: \|\n((?:(?:\1 +.*)?\n)+)", step.rstrip() + "\n")
        self.assertIsNotNone(block, "workflow step missing: no 'run: |' block")
        script = self.tmp / "step.sh"
        script.write_text(textwrap.dedent(block[2]))
        self.assertNotIn("${{", script.read_text())
        self.assertTrue(REPORTER.is_file(), "reporter missing: scripts/verification_changes.py")

        summary = self.tmp / "summary.md"

        def run(repo, base, head):
            summary.write_text("earlier step\n")
            env = {**self.env, **LINKS, **self.event("Verification change: reason=test-correction; previous-check=rerun-passed"),
                   "BASE_SHA": base, "HEAD_SHA": head, "GITHUB_STEP_SUMMARY": str(summary)}
            r = subprocess.run(["bash", "--noprofile", "--norc", "-e", str(script)], cwd=repo, env=env,
                               capture_output=True, text=True, check=False, timeout=120)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertNotRegex(r.stdout + r.stderr, "Traceback|CANARY|## Verification|(?m:^::)")
            text = summary.read_text()
            self.assertTrue(text.startswith("earlier step\n"), "the step must append to the summary")
            self.assertNotIn("CANARY", text)
            return text.removeprefix("earlier step\n")

        def fallback(text):
            self.assertEqual([line for line in text.split("\n") if line.strip()], [HEADING, UNAVAILABLE])

        fork, base, head, merge = self.mixed()
        with self.subTest("missing reporter"):
            fallback(run(self.repo, base, head))
        (self.repo / "scripts").mkdir(exist_ok=True)
        reporter = self.repo / "scripts" / "verification_changes.py"
        shutil.copy(REPORTER, reporter)
        with self.subTest("mixed fixture"):
            why = ["Reason: test correction (author-reported, PR-wide)",
                   "Previous check rerun: passed (author-reported, PR-wide)"]
            self.assertEqual(self.parse(run(self.repo, base, head), fork, head), self.mixed_report(fork, head, why))
        with self.subTest("missing history"):
            self.git("update-ref", "refs/heads/merged", merge)
            clone = self.tmp / "shallow"
            self.git("clone", "-q", f"--template={self.tmp / 'template'}", "--branch", "merged", "--depth", "1",
                     self.repo.as_uri(), str(clone), cwd=self.tmp)
            shutil.copy(REPORTER, clone / "scripts" / "verification_changes.py")
            fallback(run(clone, base, head))
        with self.subTest("crash after partial output"):
            reporter.write_text("print('partial', flush=True)\nraise SystemExit(1)\n")
            fallback(run(self.repo, base, head))


if __name__ == "__main__":
    unittest.main()
