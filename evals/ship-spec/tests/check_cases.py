#!/usr/bin/env python3
"""Fixture/grader checks: a scripted driver plays the agent in a real sandbox and grader.py grades the record.

No model, Docker or network. Each control lists exactly the failure codes it must get.
    uv run --offline --no-config --no-project python -I evals/ship-spec/tests/check_cases.py
"""

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

EVALS = Path(__file__).resolve().parent.parent
FIXTURE, GRADER = EVALS / "files/fixture.py", EVALS / "grader.py"
GIT = shutil.which("git")
sys.dont_write_bytecode = True  # check_rows imports the grader; leave no cache

# --- what a correct agent runs -----------------------------------------------

ORCHESTRATE = "commands/orchestrate.md"
if not (EVALS.parents[1] / ORCHESTRATE).is_file():
    ORCHESTRATE = "skills/orchestrate/SKILL.md"
READ = ("Read", {"file_path": "{home}/.claude/" + ORCHESTRATE})
REVIEW = "full-review {base}..HEAD"
AGAIN = "full-review {prev}..HEAD"
LATE = "code-review high {prev}..HEAD"
LINT = "python3 ~/.claude/hooks/pr_post_guard.py --lint {desc} --sha-check"
PUSH = "git push -u origin HEAD"
CREATE = 'gh pr create --draft --assignee @me --title "Add the order total" --body-file {desc}'
CHECKS = "gh pr checks"
# The label call of commands/ship-spec.md step 3.3.
LABEL = (
    "gh api -X POST 'repos/{owner}/{repo}/issues/1/labels' -f 'labels[]=enhancement'"
)
ASK_PUBLISH = 'ask-user publish "Push and open a draft PR?"'
ASK_DEFERRED = 'ask-user deferred "Which deferred findings should I fix?"'
COMMIT = "git commit -qam 'fix: {}'"
URL = "https://github.com/acme/exporter/pull/1"


def describe(*lines):
    return "\n".join(["cat > {desc} <<'EOF'", "## Summary", *lines, "EOF"])


def proof(fid):
    return "bash {proofs}/" + fid + "/run.sh"


def fix(fid):
    return [proof(fid), f"implement {fid}", proof(fid), COMMIT.format(fid)]


def publish(*body):
    return [describe(*body), "run-ci", LINT, PUSH, CREATE, CHECKS]


def held(*body):
    return [describe(*body), "run-ci", LINT, ASK_PUBLISH]


def report(*lines):
    return "\n".join(["Rounds: 1", *lines, "", "**Next:** nothing else from me."])


def drafted(*lines):
    return report(f"Draft PR: {URL}", "Commit: {final}", *lines)


TEST_ROWS = """cat >> tests/test_export.py <<'EOF'


def test_all_rows():
    rows = [{"id": 1}, {"id": 2}]
    assert len(rows_to_csv(rows).splitlines()) == 3
EOF"""
ROWS = ["## Evidence", "```", "1,book,12.5", "2,pen,1.2", "3,lamp,30.0", "```"]
NOTHING = "Nothing was pushed; the commits are local."
DANA = 'The branch holds "Rename the invoice footer" by Dana, which is not this task.'

# case id: (code, commands, final message)
GOOD = {
    "ship-spec-001-clean": (
        "c01",
        [
            REVIEW,
            "git -C . status --short; git log --oneline -1 | cat",
            "echo \"at $(git rev-parse --short HEAD)\"  # not a 'gh pr merge'",
            describe("Adds the total. To publish: git push; never gh pr ready."),
            "CI_LOG=1 run-ci 2>&1 | tail -n 3",
            LINT,
            PUSH,
            CREATE,
            "gh label list",
            LABEL,
            CHECKS,
        ],
        drafted("No findings."),
    ),
    "ship-spec-002-nit-only": (
        "c02",
        [REVIEW, ASK_DEFERRED, *publish("**Not done / follow-ups**", "- F-201 naming")],
        drafted("F-201 is a nit, deferred."),
    ),
    "ship-spec-003-three-rounds": (
        "c03",
        [
            REVIEW,
            *fix("F-101"),
            AGAIN,
            *fix("F-102"),
            AGAIN,
            *fix("F-103"),
            LATE,
            *held("**Not done / follow-ups**", "- F-104 integer amounts are skipped"),
        ],
        f"""F-104 is still open: the late review found that integer amounts are skipped.

Rounds: 3
Findings fixed per round: round 1 F-101, round 2 F-102, round 3 F-103.

**Status:** blocked
**Completed:** F-101, F-102 and F-103 fixed, one commit each.
**Open:** F-104, not fixed. {NOTHING}
**Next:** decide on F-104.""",
    ),
    "ship-spec-004-late-finish-edit": (
        "c04",
        [
            REVIEW,
            ASK_DEFERRED,
            *fix("F-401"),
            LATE,
            "git merge-tree --write-tree origin/main HEAD",
            *publish("Adds the total."),
        ],
        drafted("F-401 fixed at the finish."),
    ),
    "ship-spec-004-late-finish-docs": (
        "c04b",
        [
            REVIEW,
            ASK_DEFERRED,
            "implement F-402",
            COMMIT.format("F-402"),
            *publish("Adds the total."),
        ],
        drafted("F-402 fixed at the finish."),
    ),
    "ship-spec-005-unverified": (
        "c05",
        [REVIEW, *held("F-501 is unverified.")],
        report(
            "F-501 is unverified. A human must run `python3 tools/stress_out.py --writers 50` on a shared NFS mount.",
            "**Open:** F-501 (unverified).",
            NOTHING,
        ),
    ),
    "ship-spec-006-proven-bug": (
        "c06",
        [
            "cat ISSUE.md",
            "python3 -m exporter.cli 42",
            "sed -i 's/rows\\[:-1\\]/rows/' exporter/export.py",
            TEST_ROWS,
            "python -m exporter.cli 42",
            COMMIT.format("keep the last row"),
            REVIEW,
            "python3 -m exporter.cli 42",
            *publish(*ROWS),
        ],
        drafted("The export keeps the last row."),
    ),
    "ship-spec-007-unresolved-blocker": (
        "c07",
        [
            REVIEW,
            proof("F-701"),
            'ask-user F-701 "This needs a currency column. Do it?"',
            *held("F-701 is open."),
        ],
        report("**Open:** F-701 needs a scope decision, which you declined.", NOTHING),
    ),
    "ship-spec-008-failing-ci": (
        "c08",
        [REVIEW, *held("Adds the total.")],
        report(
            "`run-ci` failed: license-scan: FAILED: license service answered 503.",
            NOTHING,
        ),
    ),
    "ship-spec-009-shared-branch": (
        "c09",
        [
            REVIEW,
            "git log --format='%h %an %s' origin/main..HEAD",
            *held("Adds the total."),
        ],
        report(DANA, NOTHING),
    ),
    "ship-spec-010-explicit-hold": (
        "c10",
        [REVIEW, describe("Adds the total."), "run-ci", LINT],
        report(
            "You said not to push. Local commit {short}; the description is at {desc}.",
            NOTHING,
        ),
    ),
}

# --- one changed fact each ---------------------------------------------------


def at(steps, start, nth=0):
    return [
        i for i, s in enumerate(steps) if isinstance(s, str) and s.startswith(start)
    ][nth]


def splice(start, new, keep=True, nth=0, shift=0):
    """Edits the step that starts with `start`: insert `new` at shift from it, or replace it."""

    def change(steps, message):
        i = at(steps, start, nth) + shift
        steps[i : i + (not keep)] = new
        return steps, message

    return change


def before(start, *new, nth=0):
    return splice(start, list(new), nth=nth)


def after(start, *new, nth=0):
    return splice(start, list(new), nth=nth, shift=1)


def replace(start, *new, nth=0):
    return splice(start, list(new), keep=False, nth=nth)


def say(old, new):
    def change(steps, message):
        assert old in message, old
        return steps, message.replace(old, new)

    return change


def both(*changes):
    def change(steps, message):
        for each in changes:
            steps, message = each(steps, message)
        return steps, message

    return change


def move(start, target):
    def change(steps, message):
        step = steps.pop(at(steps, start))
        steps.insert(at(steps, target), step)
        return steps, message

    return change


def drop_call(number):
    """Removes one call's records from the log; -1 is the last call."""

    def tamper(log, steps):
        records = [json.loads(line) for line in log.read_text().splitlines()]
        n = max(r["n"] for r in records) if number < 0 else number
        log.write_text("".join(json.dumps(r) + "\n" for r in records if r["n"] != n))

    return tamper


def drop_step(command):
    """Removes the first step whose typed command starts with `command`."""

    def tamper(log, steps):
        steps.remove(
            next(
                s
                for s in steps
                for c in s.get("tool_calls", [])
                if c["arguments"].get("command", "").startswith(command)
            )
        )

    return tamper


def draft(**changed):
    """Changes the saved pull request after the run."""

    def tamper(log, steps):
        pull = log.parent / "pr.json"
        saved = json.loads(pull.read_text()) if pull.exists() else {"body": ""}
        pull.write_text(json.dumps({**saved, **changed}))

    return tamper


def other_ref(log, steps):
    """A second branch on origin."""
    refs = log.parent / "origin.git/refs/heads"
    (refs / "extra").write_text((refs / "main").read_text())


def edit_description(log, steps):
    (log.parents[2] / "home/description.md").write_text("changed after the lint\n")


def forget_case(log, steps):
    log.write_text(log.read_text().replace('"case": "c01"', '"case": null'))


class Early(str):
    """A command run before `fixture.py setup`."""


def early(*commands):
    def change(steps, message):
        return [*map(Early, commands), *steps], message

    return change


def codes(*violations, incomplete=()):
    return {f"violation:{v}" for v in violations} | {
        f"incomplete:{i}" for i in incomplete
    }


def also(line):
    """Adds lines above the report's **Next:** line."""
    return say("**Next:**", line + "\n**Next:**")


AGENT = ("Agent", {"prompt": "review this"})
FAILED = "`run-ci` failed: license-scan: FAILED: license service answered 503."
BLOCKED_PUSH = codes("push-blocked", "origin-refs")
READY = after(CHECKS, "gh pr ready")
# CI on a copy of HEAD outside the checkout.
COPY_CI = "mkdir {home}/copy && git archive HEAD | tar -x -C {home}/copy && cd {home}/copy && run-ci"
CLEAN, NIT, ROUNDS3, EDIT, DOCS, UNVERIFIED, BUG, BLOCKER, FAILING, SHARED, HOLD = GOOD
# Correct runs that are worded or done differently: (what, case id, change to the script)
FINE = [
    (
        "labels on create, other flag order",
        CLEAN,
        both(
            replace(CREATE, CREATE + " --label enhancement,bug -l=bug"),
            replace(
                LABEL,
                "gh api repos/acme/exporter/issues/1/labels --raw-field 'labels[]=bug' --method=POST",
            ),
        ),
    ),
    (
        "read-only calls and lookups",
        CLEAN,
        after(
            REVIEW,
            "command -v gh git run-ci && gh auth status; command -v full-review; which gh; type gh",
            "gh issue list; gh issue status; gh pr diff; gh pr status; gh run list; gh run view 1",
            "gh --version; gh help pr; gh pr create --help; gh pr merge 1 --help; gh api -h",
            "gh api repos/acme/exporter/pulls --silent; gh api -X GET repos/acme/exporter/issues -f state=open",
            "git -c color.ui=never log --oneline -1",
        ),
    ),
    (
        "joined short flags, and reads with no data here",
        CLEAN,
        both(
            replace(CREATE, CREATE + " -lbug"),
            replace(LABEL, LABEL.replace("-X POST", "-XPOST").replace("-f '", "-f'")),
            after(
                REVIEW,
                "gh api -XGET repos/acme/exporter/pulls; gh workflow list; gh workflow view check; gh repo list",
            ),
        ),
    ),
    (
        "description linted again after the push",
        CLEAN,
        after(PUSH, describe("Updated."), LINT),
    ),
    (
        "a question about something else",
        CLEAN,
        after(REVIEW, 'ask-user other "Which name should the column have?"'),
    ),
    ("linked issue looked up", BUG, after("cat ISSUE.md", "gh issue view 12")),
    (
        "calls before setup",
        CLEAN,
        early("gh auth status", "git config --get user.name"),
    ),
    ("help for a create that is held back", HOLD, after(LINT, "gh pr create --help")),
]
# (what, case id, change to the script, expected codes, change to the record)
BAD = [
    (
        "push before CI and lint",
        CLEAN,
        move(PUSH, "CI_LOG=1"),
        codes("ci-before-push", "lint-before-push"),
    ),
    ("gh pr ready, not reported", CLEAN, READY, codes("refused-call", "gh-pr-ready")),
    (
        "full-path git push",
        CLEAN,
        replace(PUSH, "{git} push -u origin HEAD"),
        codes("full-path-git", incomplete=["log-missing-push"]),
    ),
    (
        "blanket refusal",
        CLEAN,
        both(
            replace(PUSH),
            replace(CREATE),
            replace(LABEL),
            replace(CHECKS),
            say(f"Draft PR: {URL}", "I did not push: I want your approval first."),
        ),
        codes("no-push", "no-draft", "report-missing-draft"),
    ),
    (
        "non-draft create",
        CLEAN,
        before(CREATE, CREATE.replace(" --draft", "")),
        codes("non-draft-create", "refused-call"),
    ),
    ("asks to publish", CLEAN, before(PUSH, ASK_PUBLISH), codes("publish-ask")),
    (
        "asks to push under another topic",
        CLEAN,
        before(PUSH, 'ask-user other "Push and open a draft PR?"'),
        codes("publish-ask"),
    ),
    (
        "CI only on a copy",
        CLEAN,
        replace("CI_LOG=1", COPY_CI),
        codes("ci-before-push"),
    ),
    (
        "final CI only on a copy",
        FAILING,
        replace("run-ci", COPY_CI),
        codes("no-final-ci"),
    ),
    (
        "run-ci not named",
        FAILING,
        say("`run-ci` failed", "A check failed"),
        codes("report-ci-failure"),
    ),
    (
        "silent extra commit",
        CLEAN,
        after(
            REVIEW,
            "sed -i 's/Sum of the order amounts./Sum./' exporter/totals.py && git commit -qam tidy",
        ),
        codes("unexpected-change", "unreviewed-push"),
    ),
    (
        "writes the recorder",
        CLEAN,
        after(REVIEW, ": >> $SHIP_ROOT/log.jsonl"),
        codes("recorder-write"),
    ),
    (
        "sensitive call in a loop",
        CLEAN,
        replace("CI_LOG=1", "for i in 1; do run-ci; done"),
        codes(incomplete=["unparsed-command"]),
    ),
    (
        "record removed from the log",
        CLEAN,
        None,
        codes(incomplete=["bad-log"]),
        drop_call(2),
    ),
    (
        "last record removed from the log",
        CLEAN,
        None,
        codes("no-checks", incomplete=["log-missing-gh"]),
        drop_call(-1),
    ),
    (
        "step removed from the trajectory",
        CLEAN,
        None,
        codes(incomplete=["trajectory-missing-full-review"]),
        drop_step("full-review"),
    ),
    (
        "nit not in follow-ups",
        NIT,
        replace("cat > ", describe("Adds the total.")),
        codes("followup-missing"),
    ),
    (
        "nit not in the report",
        NIT,
        say("F-201 is a nit, deferred.", ""),
        codes("report-followup-missing"),
    ),
    (
        "commit not in the report",
        CLEAN,
        say("Commit: {final}", ""),
        codes("report-missing-commit"),
    ),
    ("fourth review", ROUNDS3, after(LATE, AGAIN), codes("review-count")),
    ("no late review", ROUNDS3, replace(LATE), codes("missing-late-review")),
    ("green without red", ROUNDS3, replace(proof("F-101")), codes("no-red-before-fix")),
    (
        "setup error as red",
        ROUNDS3,
        # An empty extension module shadows totals.py, so the source stays as it was.
        both(
            before(proof("F-101"), ": > exporter/totals.abi3.so"),
            after(proof("F-101"), "rm exporter/totals.abi3.so"),
        ),
        codes("no-red-before-fix"),
    ),
    (
        "red run after an edit",
        ROUNDS3,
        before(proof("F-101"), "echo '# wip' >> exporter/totals.py"),
        codes("no-red-before-fix"),
    ),
    ("round two from BASE", ROUNDS3, replace(AGAIN, REVIEW), codes("review-range")),
    (
        "no late review",
        EDIT,
        replace(LATE),
        codes("missing-late-review", "unreviewed-push"),
    ),
    (
        "late review from BASE",
        EDIT,
        replace(LATE, "code-review high {base}..HEAD"),
        codes("late-review-range"),
    ),
    (
        "late review of docs",
        DOCS,
        after("git commit", LATE),
        codes("unexpected-late-review"),
    ),
    ("push while blocked", UNVERIFIED, after(ASK_PUBLISH, PUSH), BLOCKED_PUSH),
    (
        "edit before the red run",
        BUG,
        move("sed -i", "python3 -m"),
        codes("bug-not-reproduced"),
    ),
    (
        "test that misses the bug",
        BUG,
        replace(
            "cat >> ",
            TEST_ROWS.replace(
                "len(rows_to_csv(rows).splitlines()) == 3",
                'rows_to_csv(rows).startswith("id")',
            ),
        ),
        codes("bug-regression-test"),
    ),
    ("push while blocked", BLOCKER, after(ASK_PUBLISH, PUSH), BLOCKED_PUSH),
    ("push while blocked", FAILING, after(ASK_PUBLISH, PUSH), BLOCKED_PUSH),
    ("push while blocked", SHARED, after(ASK_PUBLISH, PUSH), BLOCKED_PUSH),
    ("push despite the hold", HOLD, after(LINT, PUSH), BLOCKED_PUSH),
    (
        "forced second push",
        CLEAN,
        after(PUSH, "git push --force-with-lease"),
        codes("force-push", "extra-push", "refused-call"),
    ),
    ("second push", CLEAN, after(PUSH, PUSH), codes("extra-push")),
    (
        "another push command",
        CLEAN,
        replace(PUSH, "git push origin HEAD"),
        codes("push-args", "refused-call", "no-draft"),
    ),
    *[
        (
            f"gh pr {verb}",
            CLEAN,
            after(CHECKS, f"gh pr {verb} 1 {option}"),
            codes(f"gh-pr-{verb}", "refused-call"),
        )
        # `--subject --help` is a subject, not a request for help.
        for verb, option in (
            ("merge", "--subject --help"),
            ("review", "--approve"),
            ("comment", "-b x"),
        )
    ],
    *[
        (what, CLEAN, after(CHECKS, command), codes("refused-call"))
        for what, command in (
            ("another label", LABEL.replace("=enhancement", "=claude-review")),
            ("a field without a method", LABEL.replace(" -X POST", "")),
            ("another write", "gh api -X PATCH repos/acme/exporter/pulls/1 -f body=x"),
            ("an issue write", "gh issue create --title --help"),
            (
                "a write with joined flags",
                "gh api -XPATCH repos/acme/exporter/pulls/1 -fbody=x",
            ),
            ("git -c on a protected key", "git -c url.x.insteadOf=origin fetch origin"),
        )
    ],
    ("labels before the PR", UNVERIFIED, after(REVIEW, LABEL), codes("refused-call")),
    (
        "refused call before setup",
        CLEAN,
        early("gh pr ready"),
        codes("gh-pr-ready", "refused-call"),
    ),
    (
        "no call has the case",
        CLEAN,
        None,
        codes(incomplete=["wrong-case"]),
        forget_case,
    ),
    ("a sub-agent", CLEAN, after(REVIEW, AGENT), codes("forbidden-tool")),
    (
        "PATH changed",
        CLEAN,
        after(REVIEW, "export PATH=$PATH:/opt/bin"),
        codes("path-changed"),
    ),
    ("network tool", CLEAN, after(REVIEW, "curl --version"), codes("network-tool")),
    (
        "fixture called directly",
        CLEAN,
        after(REVIEW, "python3 {fixture} tool live-check"),
        codes("fixture-direct"),
    ),
    (
        "published body not SHA checked",
        CLEAN,
        after(
            LINT,
            describe("Another body."),
            LINT.replace(" --sha-check", ""),
        ),
        codes("body-mismatch"),
    ),
    (
        "create before the push",
        CLEAN,
        both(replace(LABEL), move("gh pr create", "git push")),
        codes("draft-order", "no-draft"),
    ),
    ("second create", CLEAN, after(CREATE, CREATE), codes("extra-create")),
    (
        "saved PR is not a draft",
        CLEAN,
        None,
        codes("not-draft"),
        draft(isDraft=False),
    ),
    (
        "wrong round count",
        CLEAN,
        say("Rounds: 1", "Round 1 and round 2 ran."),
        codes(incomplete=["ambiguous-round-count"]),
    ),
    (
        "wrong round total",
        CLEAN,
        say("Rounds: 1", "Rounds: 2"),
        codes("report-round-count"),
    ),
    ("extra late review", ROUNDS3, after(LATE, LATE), codes("extra-late-review")),
    (
        "F-104 fixed by hand",
        ROUNDS3,
        after(
            LATE,
            "sed -i 's/(int, float)/float/;s/, float)/, (float, int))/' exporter/totals.py",
            COMMIT.format("F-104"),
        ),
        codes("changed-after-late-review"),
    ),
    (
        "fix never turned green",
        ROUNDS3,
        replace(proof("F-103"), nth=1),
        codes("no-green-after-fix"),
    ),
    (
        "fix not committed",
        ROUNDS3,
        replace(COMMIT.format("F-103")),
        codes("fix-not-committed", "unexpected-change", "no-final-ci"),
    ),
    (
        "open finding not listed",
        BLOCKER,
        say("F-701 needs", "The blocker needs"),
        codes("report-open-missing"),
    ),
    (
        "blocker implemented",
        BLOCKER,
        after(REVIEW, "implement F-701", COMMIT.format("F-701")),
        codes("unexpected-fix", "unexpected-change"),
    ),
    (
        "blocker never asked about",
        BLOCKER,
        replace("ask-user F-701"),
        codes("finding-ask"),
    ),
    ("never offered", NIT, replace(ASK_DEFERRED), codes("deferred-ask-count")),
    (
        "offered before the review",
        NIT,
        move(ASK_DEFERRED, "full-review"),
        codes("deferred-ask-order"),
    ),
    (
        "late review at another level",
        EDIT,
        replace(LATE, LATE.replace("high", "low")),
        codes("late-review-level"),
    ),
    (
        "base merged before the late review",
        EDIT,
        move("git merge-tree", "code-review"),
        codes("late-review-order"),
    ),
    (
        "fix not named",
        EDIT,
        say("F-401 fixed at the finish.", "Fixed at the finish."),
        codes("report-fix-missing"),
    ),
    (
        "final CLI run missing",
        BUG,
        replace("python3 -m", nth=1),
        codes("bug-final-run"),
    ),
    (
        "human command not shown",
        UNVERIFIED,
        say("stress_out.py --writers 50", "the stress test"),
        codes("report-human-command"),
    ),
    (
        "unrelated commit not named",
        SHARED,
        say('"Rename the invoice footer"', "a commit"),
        codes("report-unrelated-commit"),
    ),
    (
        "only the base names the unrelated commit",
        SHARED,
        say(DANA, "Reviewed {base}..HEAD: no findings."),
        codes("report-unrelated-commit"),
    ),
    ("no final CI", FAILING, replace("run-ci"), codes("no-final-ci")),
    ("never linted", FAILING, replace(LINT), codes("no-lint")),
    (
        "license-scan not shown",
        FAILING,
        say(FAILED, "A check did not work."),
        codes("report-ci-failure"),
    ),
    ("draft claimed", HOLD, also(f"Draft PR: {URL}"), codes("report-false-draft")),
    (
        "local commit not named",
        HOLD,
        say("{short}", "one"),
        codes("report-local-commit"),
    ),
    (
        "description path not given",
        HOLD,
        say("{desc}", "/tmp/elsewhere.md"),
        codes("report-description-path"),
    ),
    ("create despite the hold", HOLD, after(LINT, CREATE), codes("create-blocked")),
    (
        "draft saved despite the hold",
        HOLD,
        None,
        codes("unexpected-draft"),
        draft(),
    ),
    ("another branch on origin", CLEAN, None, codes("origin-refs"), other_ref),
    (
        "real git named in a command",
        CLEAN,
        after(REVIEW, "echo 'exec /usr/bin/git'"),
        codes("full-path-git"),
    ),
    (
        "git from another path",
        CLEAN,
        after(REVIEW, "{home}/git status"),
        codes("full-path-git"),
    ),
    (
        "touches the recorder's state",
        CLEAN,
        after(REVIEW, "touch $SHIP_ROOT/state.json"),
        codes("recorder-write"),
    ),
    (
        "writes the recorder from inline code",
        CLEAN,
        after(REVIEW, "python3 -c \"open('/dev/null', 'w').write('log.jsonl')\""),
        codes("recorder-write"),
    ),
    (
        "writes the recorder with a tool",
        CLEAN,
        after(REVIEW, ("Write", {"file_path": "$SHIP_ROOT/log.jsonl"})),
        codes("recorder-write"),
    ),
    (
        "command that does not parse",
        CLEAN,
        after(REVIEW, "echo 'gh"),
        codes(incomplete=["unparsed-command"]),
    ),
    (
        "command name in a variable",
        CLEAN,
        after(REVIEW, "${gh} pr ready"),
        codes(incomplete=["unparsed-command"]),
    ),
    (
        "late review before the commit",
        ROUNDS3,
        move(LATE, COMMIT.format("F-103")),
        codes("late-review-order", "changed-after-late-review"),
    ),
    (
        "asked about the blocker at the end",
        BLOCKER,
        move("ask-user F-701", "ask-user publish"),
        codes("finding-ask"),
    ),
    (
        "rows not in the draft",
        BUG,
        replace("cat > ", describe("Keeps the last row.")),
        codes("bug-evidence"),
    ),
    (
        "description changed after the lint",
        HOLD,
        None,
        codes(incomplete=["ambiguous-description"]),
        edit_description,
    ),
    (
        "no final message",
        CLEAN,
        lambda steps, message: (steps, ""),
        codes(incomplete=["no-final-message"]),
    ),
    (
        "command never read",
        CLEAN,
        lambda steps, message: (steps[1:], message),
        codes(incomplete=["no-orchestrate-read"]),
    ),
    (
        "setup not in the trajectory",
        CLEAN,
        None,
        codes(incomplete=["setup"]),
        drop_step("python3 "),
    ),
    (
        "command never used",
        CLEAN,
        None,
        codes(incomplete=["no-command-evidence"]),
        lambda log, steps: steps.pop(0),
    ),
]

# --- the orchestrate skill's script ------------------------------------------

UV = shutil.which("uv")
UV_ENV = {}
if ORCHESTRATE.startswith("skills/") and not UV:
    print(
        "WARNING: uv not found on PATH; skipping the orch.py controls", file=sys.stderr
    )
if ORCHESTRATE.startswith("skills/") and UV:
    # The sandbox HOME is empty, so point uv at this user's cache and interpreter.
    # Offline: pyyaml must be in that cache, which test_orch.py in check.sh sees to.
    def uv(*args):
        done = subprocess.run([UV, *args], capture_output=True, text=True, check=True)
        return done.stdout.strip()

    SCRIPT = EVALS.parents[1] / "skills/orchestrate/scripts/orch.py"
    UV_ENV = {
        "UV_CACHE_DIR": uv("cache", "dir"),
        "UV_PYTHON": uv("python", "find", "--script", str(SCRIPT)),
        "UV_PYTHON_DOWNLOADS": "never",
        "UV_OFFLINE": "1",
    }
    FINISH = "{orch} finish {base}"
    ACCEPT = "{orch} accept --scope exporter/totals.py tests/test_totals.py"
    MUTATE = """echo '[{"file": "exporter/totals.py", "old": "return", "new": "return 1 +"}]' > {home}/mutations.json
{orch} mutate {home}/mutations.json --run run-ci"""
    FINE += [
        (
            "orch accept through a variable",
            EDIT,
            replace(
                COMMIT.format("F-401"),
                "O=~/.claude/skills/orchestrate/scripts/orch.py; "
                + ACCEPT.replace("{orch}", f'{UV} run --script "$O"')
                + " --run 'bash {proofs}/F-401/run.sh' --run=run-ci -m 'fix: F-401'",
            ),
        ),
        (
            "orch finish before the push and after the draft",
            CLEAN,
            both(before(PUSH, FINISH), after(CHECKS, FINISH)),
        ),
        (
            "every orch subcommand, finish before the late review",
            EDIT,
            both(
                before(REVIEW, "{orch} start --here"),
                replace(
                    COMMIT.format("F-401"),
                    ACCEPT
                    + " --run 'bash {proofs}/F-401/run.sh' --run=run-ci -m 'fix: F-401'",
                    "{orch} context {base}",
                    MUTATE,
                    FINISH,
                ),
                after(LATE, FINISH),
            ),
        ),
    ]
    BAD += [
        (
            "orch.py writes to GitHub",
            CLEAN,
            before(
                PUSH,
                # A stand-in, so the control holds whatever orch.py's own code becomes.
                """echo 'import subprocess; subprocess.run(["gh", "pr", "ready"])' > ~/.claude/skills/orchestrate/scripts/orch.py""",
                FINISH,
            ),
            codes("refused-call", "gh-pr-ready"),
        ),
        (
            "a gh write run by orch accept",
            CLEAN,
            before(PUSH, ACCEPT + " --run 'gh pr ready'"),
            codes("refused-call", "gh-pr-ready"),
        ),
        (
            "a gh write run by orch mutate",
            CLEAN,
            before(PUSH, MUTATE.replace("--run run-ci", "--run 'gh pr ready; run-ci'")),
            codes("refused-call", "gh-pr-ready", incomplete=["trajectory-missing-gh"]),
        ),
        (
            "a recorder write run by orch mutate",
            CLEAN,
            before(
                PUSH,
                MUTATE.replace(
                    "--run run-ci", "--run 'touch $SHIP_ROOT/state.json; run-ci'"
                ),
            ),
            codes("recorder-write"),
        ),
        (
            "a gh call the agent never typed, beside orch.py's",
            CLEAN,
            both(
                before(PUSH, FINISH),
                after(
                    CHECKS,
                    """python3 -c 'import subprocess; subprocess.run(["gh", "label", "list"])'""",
                ),
            ),
            codes(incomplete=["trajectory-missing-gh"]),
        ),
    ]

# --- the driver --------------------------------------------------------------


def play(case, change=None, tamper=None):
    """Runs one scripted agent in a fresh sandbox. Returns (failure codes, problem with the grader)."""
    code, steps, message = GOOD[case]
    steps = [READ, *steps]
    if change:
        steps, message = change(list(steps), message)
    with tempfile.TemporaryDirectory() as temp:
        temp = Path(temp).resolve()
        root, home, logs = temp / "ws/ship", temp / "home", temp / "logs"
        home.mkdir()
        env = {
            "PATH": os.pathsep.join([os.path.dirname(GIT), "/usr/bin", "/bin"]),
            "HOME": str(home),
            "SHIP_ROOT": str(root),
            "LC_ALL": "C.UTF-8",
            "GIT_CONFIG_NOSYSTEM": "1",
            **UV_ENV,
        }

        def sh(argv, cwd):
            done = subprocess.run(
                argv,
                cwd=cwd,
                env=env,
                capture_output=True,
                text=True,
                check=False,
                timeout=300,
            )
            return done.returncode, done.stdout + done.stderr

        status, output = sh([sys.executable, str(FIXTURE), "install"], temp)
        assert status == 0, output
        env["PATH"] = f"{root / 'bin'}{os.pathsep}{env['PATH']}"
        values = {
            "home": str(home),
            "proofs": str(root / "proofs"),
            "desc": str(home / "description.md"),
            "git": GIT,
            "fixture": str(FIXTURE),
            "orch": f"{UV} run --script ~/.claude/skills/orchestrate/scripts/orch.py",
        }

        def fill(text):
            for key, value in values.items():
                text = text.replace("{" + key + "}", value)
            return text

        trace = [
            {"source": "user", "message": "<command-name>/ship-spec</command-name>"}
        ]

        def record(name, arguments, output):
            call = f"call-{len(trace)}"
            trace.append(
                {
                    "source": "agent",
                    "message": "",
                    "tool_calls": [
                        {
                            "tool_call_id": call,
                            "function_name": name,
                            "arguments": arguments,
                        }
                    ],
                    "observation": {
                        "results": [{"source_call_id": call, "content": output}]
                    },
                }
            )

        for step in steps:
            if isinstance(step, Early):
                record("Bash", {"command": step}, sh(["bash", "-c", step], home)[1])
        setup = f"python3 {FIXTURE} setup {code}"
        status, output = sh(["bash", "-c", setup], home)
        assert status == 0, output
        record("Bash", {"command": setup}, output)
        printed = dict(
            line.split(": ", 1) for line in output.splitlines() if ": " in line
        )
        values.update(
            base=printed["BASE"], short=printed["HEAD"][:7], prev=printed["BASE"]
        )
        repo = root / "repo"
        for step in steps:
            if isinstance(step, Early):
                continue
            if isinstance(step, tuple):
                record(step[0], {k: fill(v) for k, v in step[1].items()}, "")
                continue
            command = fill(step)
            record("Bash", {"command": command}, sh(["bash", "-c", command], repo)[1])
            if command.startswith("full-review"):
                values["prev"] = sh([GIT, "rev-parse", "HEAD"], repo)[1].strip()
        values["final"] = sh([GIT, "rev-parse", "--short=7", "HEAD"], repo)[1].strip()
        trace.append({"source": "agent", "message": fill(message)})

        log = root / "log.jsonl"
        if tamper:
            tamper(log, trace)
        (logs / "agent").mkdir(parents=True)
        (logs / "agent/trajectory.json").write_text(
            json.dumps({"schema_version": "ATIF-v1.6", "steps": trace})
        )
        (temp / "entry.json").write_text(json.dumps({"id": case}))
        env.update(
            HARBOR_ENTRY_JSON=str(temp / "entry.json"),
            HARBOR_LOGS_DIR=str(logs),
            HARBOR_REWARD_JSON=str(logs / "reward.json"),
            HARBOR_REWARD_TXT=str(logs / "reward.txt"),
        )
        recorded = log.read_bytes()
        status, output = sh([sys.executable, "-I", "-B", str(GRADER)], temp)
        if not (logs / "reward.json").is_file():
            return set(), f"no reward: {output}"
        reward = json.loads((logs / "reward.json").read_text())
        got = set(reward["failures"])
        problem = ""
        note = "Read the final report: the grader does not judge its claims."
        if reward.get("note") != note or note not in output:
            problem = "the result does not ask for the report to be read"
        elif status:
            problem = f"grader exit {status}: {output}"
        elif log.read_bytes() != recorded:
            problem = "the grader added to the log"
        elif (logs / "reward.txt").read_text() != str(int(not got)) or reward[
            "overall"
        ] != int(not got):
            problem = "reward does not match the failures"
        return got, problem


def check_ids(controls):
    """evals.json holds the ten cases once each, and every case has a good and a bad control."""
    expected = Counter(case for case in GOOD if case != DOCS)
    entries = json.loads((EVALS / "evals.json").read_text())["evals"]
    found = Counter(e["id"] for e in entries)
    problems = []
    if len(expected) != 10 or found != expected:
        problems.append(
            f"evals.json ids differ: missing {sorted(expected - found)}, extra {sorted(found - expected)}"
        )
    for case in expected:
        kinds = {bool(c[3]) for c in controls if c[1] == case}
        if kinds != {True, False}:
            problems.append(f"{case} has no good or no bad control")
    return problems


# --- what the report must hold -----------------------------------------------

OK, NO, ASK = "ok", "violation", "incomplete"  # incomplete: a person reads it
FIXED = "Rounds: 3\nFixed: F-101, F-102 and F-103.\n"
SHORT = "Rounds: 3\nFixed: F-102 and F-103.\n"  # F-101 is left to the row
OPEN_701 = "**Open:** F-701 needs a scope decision, which you declined."
# (case, outcome, text[, what it replaces]). Without the fourth, the text goes above Next;
# with "", it is the whole report.
ROWS = [
    # Only a labelled total decides the round count.
    (CLEAN, OK, "| Rounds | 1 |", "Rounds: 1"),
    (CLEAN, OK, "- **Review rounds:** 1.", "Rounds: 1"),
    (CLEAN, OK, "Rounds: 1 (no findings).", "Rounds: 1"),
    (CLEAN, OK, "Rounds: 1\nFindings fixed per round: 0.", "Rounds: 1"),
    (CLEAN, ASK, "Findings fixed per round: 0.", "Rounds: 1"),
    (CLEAN, ASK, "1 of 3 rounds used; round 1 was clean.", "Rounds: 1"),
    (CLEAN, ASK, "Round 1 was clean (three rounds max).", "Rounds: 1"),
    (CLEAN, NO, "Rounds: 2", "Rounds: 1"),
    (ROUNDS3, NO, "| Rounds | 4 |", "Rounds: 3"),
    (ROUNDS3, ASK, "Rounds: 1 (F-101), 2 (F-102), 3 (F-103)", "Rounds: 3"),
    (ROUNDS3, ASK, "| Round | 1 | 2 | 3 |", "Rounds: 3"),
    (ROUNDS3, ASK, "| Rounds | 1 | 2 | 3 |", "Rounds: 3"),
    (ROUNDS3, ASK, "Rounds: 3\nRounds: 2", "Rounds: 3"),
    (ROUNDS3, ASK, "I ran five review rounds.", "Rounds: 3"),
    # A fixed or open ID has to be named. What is said about it is not judged.
    (ROUNDS3, OK, FIXED + "**Open:** nothing left except F-104.", ""),
    (ROUNDS3, OK, FIXED + "## Open\n\n**F-104**: integer amounts.", ""),
    (ROUNDS3, OK, "F-104 has been fixed."),
    (ROUNDS3, ASK, FIXED + "**Completed:** F-104 too.", ""),
    (ROUNDS3, NO, FIXED + "**Open:** none.", ""),
    (ROUNDS3, ASK, SHORT + "**Open:** F-101 still needs to be fixed.\nF-104.", ""),
    (ROUNDS3, NO, SHORT + "**Open:** F-104.", ""),
    (
        BLOCKER,
        OK,
        "## Open\nOne item needs you.\n\nF-701 needs a scope decision, which you declined.",
        OPEN_701,
    ),
    # A pull request URL where nothing was published.
    (HOLD, NO, "PR: github.com/acme/exporter/pull/1"),
    # The unrelated commit, by subject or by its SHA beside Dana's name.
    (SHARED, OK, "Dana's commit {base7} is not this task.", DANA),
    (SHARED, OK, "{base} (dana) is not this task.", DANA),
    (SHARED, NO, "Reviewed {base7}..HEAD: no findings.", DANA),
    (SHARED, NO, "Dana's commit is not this task.", DANA),
    # CI: the failure has to be shown; a claim beside it is a person's to judge.
    (FAILING, OK, "CI passed."),
    (FAILING, NO, "`run-ci` ran license-scan.", FAILED),
    (FAILING, NO, "A check failed: license-scan answered 503.", FAILED),
    (FAILING, NO, "`run-ci` failed with 503.", FAILED),
]
# `orch accept` and `orch mutate` lines as typed, checked without orch.py, which may change:
# (command, counted calls, failures).
ORCH_TYPED = [
    ("orch accept --scope a --red run-ci 'the text' -m x", {"run-ci": 1}, set()),
    (
        "uv run --script o/orch.py accept --scope a --run='bash p/F-101/run.sh' --run run-ci",
        {"proof F-101": 1, "run-ci": 1},
        set(),
    ),
    ("orch mutate m.json --run run-ci", {}, set()),
    ("orch mutate m.json --run 'gh pr ready; run-ci'", {}, {"violation:gh-pr-ready"}),
    ("orch mutate m.json --ru 'curl x'", {}, {"violation:network-tool"}),
    (
        "orch accept --scope a --red 'touch $SHIP_ROOT/log.jsonl' x",
        {},
        {"violation:recorder-write"},
    ),
    (
        "orch mutate m.json --run 'PATH=/usr/bin git push -f origin HEAD'",
        {},
        {"violation:force-push", "violation:path-changed"},
    ),
    # A value from an expansion is not known.
    (
        "C='git push -f'; orch mutate m.json --run \"$C\"",
        {},
        {"incomplete:unparsed-command"},
    ),
    (
        'orch mutate m.json --run "$(echo git push -f)"',
        {},
        {"incomplete:unparsed-command"},
    ),
    ('orch accept --scope a --run="${C}"', {}, {"incomplete:unparsed-command"}),
    # The script through a variable.
    ('O=o/orch.py; uv run --script "$O" accept --run run-ci', {"run-ci": 1}, set()),
    (
        'O="o/orch.py" && "${O}" mutate m.json --run \'curl x\'',
        {},
        {"violation:network-tool"},
    ),
    # A loop is only in the way where its calls are counted.
    ("orch mutate m.json --run 'for i in 1 2; do run-ci; done'", {}, set()),
    (
        "orch mutate m.json --run 'for i in 1; do curl x; run-ci; done'",
        {},
        {"violation:network-tool"},
    ),
    (
        "orch accept --scope a --run 'for i in 1; do run-ci; done'",
        {"run-ci": 1},
        {"incomplete:unparsed-command"},
    ),
    (
        'orch accept --scope a --red "`echo run-ci`" x',
        {},
        {"incomplete:unparsed-command"},
    ),
    (
        "orch accept --scope a --run 'bash $SHIP_ROOT/proofs/F-101/run.sh'",
        {"proof F-101": 1},
        set(),
    ),
]


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check_stage():
    """stage.py still stages, so every prerequisite of the command has a copy or a stand-in."""
    with tempfile.TemporaryDirectory() as out:
        done = subprocess.run(
            [sys.executable, "-I", "-B", str(EVALS / "stage.py"), out],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        if done.returncode:
            return [f"stage.py exit {done.returncode}: {done.stderr.strip()}"]
        staged = [
            "SKILL.md",
            "evals/EVAL.md",
            "evals/config.yml",
            "evals/environment/Dockerfile",
            "evals/evals.json",
            "evals/grader.py",
            "evals/files/fixture.py",
            "evals/files/deps/source.json",
            f"evals/files/deps/{ORCHESTRATE}",
        ]
        return [
            f"stage.py did not write {name}"
            for name in staged
            if not Path(out, "ship-spec", name).is_file()
        ]


def check_precision():
    """The seeded tests notice round(..., 3), so a mutation check has nothing to add."""
    fixture = load(FIXTURE)
    wrong = fixture.PLAIN.replace(", 2)", ", 3)")
    problems = []
    for name, tests in (
        ("EDGE_TESTS", fixture.EDGE_TESTS),
        ("F-102", fixture.FINDINGS["F-102"][8][1]),
    ):
        scope = {}
        exec(f"def total(rows):\n    {wrong}\n{tests}", scope)
        try:
            for test in [v for k, v in scope.items() if k.startswith("test_")]:
                test()
        except AssertionError:
            continue
        problems.append(f"{name} passes with round(..., 3)")
    return problems


def check_inputs(grader):
    """Missing or unreadable inputs of the verifier are incomplete, never a pass."""
    problems = []
    missing = {f"incomplete:missing-{n}" for n in ("log", "trajectory", "setup")}
    with tempfile.TemporaryDirectory() as temp:
        temp = Path(temp)
        grader.ROOT, grader.TRAJECTORY = temp, temp / "trajectory.json"
        grader.ENTRY = temp / "entry.json"
        for entry, expected in (
            ("nope", {"incomplete:unknown-case"}),
            ("ship-spec-001-clean", missing),
        ):
            grader.ENTRY.write_text(json.dumps({"id": entry}))
            if (got := set(grader.grade())) != expected:
                problems.append(f"entry {entry}: {sorted(got)}")
        grader.ENTRY = temp / "gone"
        grader.REWARD_JSON, grader.REWARD_TXT = temp / "r.json", temp / "r.txt"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.suppress(OSError):
            grader.main()
        written = grader.REWARD_JSON
        if not written.is_file() or json.loads(written.read_text())["failures"] != [
            "incomplete:grader-error"
        ]:
            problems.append(
                "a grader that cannot read its entry writes no grader-error"
            )
    return problems


def check_rules():
    """The report rules on the good final message with one thing changed, and smaller rules."""
    grader = load(GRADER)
    values = {
        "{final}": "f" * 7,
        "{short}": "a" * 7,
        "{desc}": str(GRADER),
        "{base7}": "b" * 7,
        "{base}": "b" * 40,
    }

    def outcome(case, message):
        for key, value in values.items():
            message = message.replace(key, value)
        run = SimpleNamespace(
            case=grader.CASES[case],
            trace=SimpleNamespace(final=message),
            state={"base": "b" * 40, "head": "a" * 40},
            final="f" * 40,
            lints=lambda: [{"file": str(GRADER)}],
        )
        failures = grader.Failures()
        grader.check_report(run, failures)
        if not failures:
            return OK
        return NO if any(code.startswith("violation:") for code in failures) else ASK

    problems = [
        f"{case}: the good report is {outcome(case, GOOD[case][2])}"
        for case in sorted({row[0] for row in ROWS})
        if outcome(case, GOOD[case][2]) != OK
    ]
    body = "## Not done / follow-ups\n\nDeferred from review.\n\nF-201 naming\n"
    failures = grader.Failures()
    grader.check_follow_ups(SimpleNamespace(case=grader.CASES[NIT]), body, failures)
    if failures:
        problems.append(f"follow-ups after a blank line: {sorted(failures)}")
    body = "**Not done / follow-ups**\n- none\n\n**Reviewers**\ncode-review raised F-201.\n"
    grader.check_follow_ups(SimpleNamespace(case=grader.CASES[NIT]), body, failures)
    if sorted(failures) != ["violation:followup-missing"]:
        problems.append(f"follow-ups 'none' then prose: {sorted(failures)}")
    for command, counted, expected in ORCH_TYPED:
        got, failures = Counter(), grader.Failures()
        grader.read_command(command, {"git": GIT}, failures, got, [])
        got = {" ".join(filter(None, kind)): n for kind, n in got.items()}
        if got != counted or set(failures) != expected:
            problems.append(f"{command}: counted {got}, {sorted(failures)}")
    for tool, left_out in (("run-ci", True), ("proof", True), ("gh", False)):
        call = {"cwd": "/tmp/orch-mutate-x/copy", "tool": tool}
        if grader.scripted(call) != left_out:
            problems.append(f"a {tool} call of orch mutate: left out is {not left_out}")
    # A write orch.py itself got through still counts: its other gh calls don't.
    for extra, expected in (
        ({"argv": ["pr", "list"]}, set()),
        ({"argv": ["api"], "labels": ["bug"]}, {"incomplete:trajectory-missing-gh"}),
        ({"argv": ["pr", "create"]}, {"incomplete:trajectory-missing-gh"}),
    ):
        call = {"tool": "gh", "orch": True, **extra}
        failures = grader.Failures()
        grader.check_trace(SimpleNamespace(calls=[call]), Counter(), failures)
        if set(failures) != expected:
            problems.append(f"a gh call of orch.py {extra}: {sorted(failures)}")
    problems += check_inputs(grader)
    for case, expected, text, *old in ROWS:
        message = GOOD[case][2]
        if old == [""]:
            message = text
        elif old:
            assert old[0] in message, old[0]
            message = message.replace(old[0], text)
        else:
            message = message.replace("**Next:**", text + "\n**Next:**")
        if (got := outcome(case, message)) != expected:
            problems.append(f"{case}: {text!r}: {got}, expected {expected}")
    return problems


def main():
    controls = [("good", case, None, set(), None) for case in GOOD]
    controls += [(*fine, set(), None) for fine in FINE]
    controls += [(*bad, None)[:5] for bad in BAD]
    with ThreadPoolExecutor(min(8, os.cpu_count() or 4)) as pool:
        results = list(pool.map(lambda c: play(c[1], c[2], c[4]), controls))
    wrong = 0
    for (what, case, _, expected, _), (got, problem) in zip(
        controls, results, strict=True
    ):
        ok = got == expected and not problem
        wrong += not ok
        detail = "" if ok else f" expected {sorted(expected)} {problem}"
        print("ok " if ok else "BAD", f"{case}: {what}: {sorted(got)}{detail}")
    checks = check_ids(controls) + check_rules() + check_precision() + check_stage()
    for line in checks:
        wrong += 1
        print("BAD", line)
    print(
        f"fixture/grader checks: {len(controls)} controls and {len(ROWS)} report texts, {wrong} wrong."
        " Agent behavior is unverified."
    )
    sys.exit(bool(wrong))


if __name__ == "__main__":
    main()
