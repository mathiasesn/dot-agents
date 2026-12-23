#!/usr/bin/env python3
"""Tests for skills/retro/scripts/mine_sessions.py."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import mine_sessions as m


def row(uuid, text, **extra):
    base = {
        "type": "user",
        "uuid": uuid,
        "timestamp": "2026-06-02T10:00:00.000Z",
        "promptSource": "typed",
        "message": {"content": text},
    }
    return {**base, **extra}


class MineSessionsTests(unittest.TestCase):
    def run_main(self, sessions, *args):
        with tempfile.TemporaryDirectory() as tmp:
            for name, rows in sessions.items():
                path = Path(tmp) / "proj" / f"{name}.jsonl"
                path.parent.mkdir(exist_ok=True)
                path.write_text("\n".join(r if isinstance(r, str) else json.dumps(r) for r in rows))
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = m.main(["--root", tmp, "--since", "2026-06-01", *args])
            return code, out.getvalue(), err.getvalue()

    def test_counts_only_people_and_each_row_once(self):
        code, out, _ = self.run_main({
            "a": [
                row("1", "1. Push and open a draft PR"),
                row("2", "from a headless run", promptSource="sdk"),
                row("3", "hook text", isMeta=True),
                row("4", "subagent", isSidechain=True),
                row("5", "task done", promptSource=None, origin={"kind": "task-notification"}),
                row("6", "too old", timestamp="2026-05-01T10:00:00.000Z"),
                "{broken",
            ],
            "b": [row("1", "1. Push and open a draft PR"), row("7", "Push and open a draft PR.")],
        })
        self.assertEqual(code, 0)
        self.assertIn("2 messages in 2 sessions; 2 were approvals", out)
        self.assertRegex(out, r"2 +2 sessions  commit, push or PR")
        self.assertRegex(out, r"2 +2 sessions  Push and open a draft PR\.")
        self.assertIn("1 unreadable lines skipped", out)

    def test_posting_outranks_pushing(self):
        _, out, _ = self.run_main({"a": [row("1", "yes, push and post")]})
        self.assertRegex(out, r"1 +1 sessions  post, reply or re-request")

    def test_a_number_that_starts_a_sentence_is_not_a_pick(self):
        _, out, _ = self.run_main({"a": [row("1", "3 tests fail, why?")]})
        self.assertIn("0 were approvals", out)

    def test_commands_and_reminders(self):
        _, out, _ = self.run_main({"a": [
            row("1", "<command-name>/retro</command-name><command-args>x</command-args>"),
            row("2", [{"type": "text", "text": "<system-reminder>noise</system-reminder>"}]),
        ]})
        self.assertRegex(out, r"1  /retro")
        self.assertIn("0 messages", out)

    def test_masks_secrets(self):
        for text, secret in [
            ("use password: hunter2hunter2", "hunter2hunter2"),
            ("the token is abc123xyz", "abc123xyz"),
            ("log in with ghp_" + "a" * 24, "a" * 24),
            ("clone https://me:s3cret@host/x", "s3cret"),
        ]:
            with self.subTest(text):
                _, out, _ = self.run_main({"a": [row("1", text)], "b": [row("2", text)]})
                self.assertIn("[masked]", out)
                self.assertNotIn(secret, out)

    def test_empty_period_and_missing_root(self):
        self.assertEqual(self.run_main({"a": []})[0], 1)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(m.main(["--root", "/nonexistent"]), 2)


if __name__ == "__main__":
    unittest.main()
