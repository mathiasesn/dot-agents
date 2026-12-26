#!/usr/bin/env python3
"""Tests for skills/recall/scripts/recall.py."""

import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import recall as r

STAMP = "2026-06-02T10:00:00.000Z"


class RecallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.repo = self.tmp / "my repo"
        self.other = self.tmp / "my repo-other"
        self.other.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "remote", "add", "origin", "github.com:Me/App.git"], check=True)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.repo)
        env = {"CLAUDE_CONFIG_DIR": str(self.tmp / "claude"), "CODEX_HOME": str(self.tmp / "codex"), "CLAUDE_CODE_SESSION_ID": "current"}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        self.count = 0

    def row(self, text, kind="user", cwd=None, **extra):
        self.count += 1
        base = {"type": kind, "uuid": str(self.count), "timestamp": STAMP, "cwd": str(cwd or self.repo)}
        return {**base, "message": {"content": [{"type": "text", "text": text}]}, **extra}

    def log(self, name, *rows, folder="claude/projects/p"):
        path = self.tmp / folder / f"{name}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(x if isinstance(x, str) else json.dumps(x) for x in rows))

    def recall(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = r.main(["--since", "2026-06-01", "--no-live", *args])
        return code, out.getvalue() + err.getvalue()

    def test_only_this_repos_attended_work_in_the_window(self):
        self.log(
            "a",
            self.row("asked here"),
            self.row("asked in a subfolder", cwd=self.repo / "src"),
            self.row("asked elsewhere", cwd=self.other),
            self.row("asked too early", timestamp="2026-05-01T10:00:00.000Z"),
            self.row("from a subagent", isSidechain=True),
            "{broken",
        )
        self.log("b", self.row("a headless run", entrypoint="sdk-cli"), self.row("headless reply", kind="assistant", entrypoint="sdk-cli"))
        self.log("current", self.row("this very session"))
        _, out = self.recall()
        self.assertIn("1 sessions", out)
        self.assertIn("asked here", out)
        self.assertIn("asked in a subfolder", out)
        for hidden in ("elsewhere", "too early", "subagent", "headless", "this very"):
            self.assertNotIn(hidden, out)

    def test_removed_worktree_is_tied_to_the_repo_by_its_prs(self):
        gone = self.tmp / "gone"
        link = {"type": "pr-link", "timestamp": STAMP, "prNumber": 7}
        self.log("mine", self.row("work in mine", cwd=gone), {**link, "prRepository": "me/app"})
        self.log("theirs", self.row("work in theirs", cwd=gone), {**link, "prRepository": "x/y"})
        self.log("both", self.row("work in both", cwd=gone), {**link, "prRepository": "me/app"}, {**link, "prRepository": "x/y"})
        _, out = self.recall()
        self.assertIn("work in mine", out)
        self.assertIn("PRs: #7", out)
        self.assertNotIn("work in theirs", out)
        self.assertNotIn("work in both", out)
        self.assertIn(f"{gone} (1 sessions, e.g. both)", out)
        self.assertIn("1 other gone folders", out)

    def test_shows_decisions_and_where_it_ended(self):
        dialog = self.row("", toolUseResult={"answers": {"Which store?": "SQLite"}})
        self.log("a", self.row("build the cache"), dialog, self.row("1"), self.row("Shall I push it?", kind="assistant"))
        _, out = self.recall()
        self.assertIn("ANSWER: Which store? → SQLite", out)
        self.assertIn("agent's last words: Shall I push it?", out)
        self.assertNotIn("USER: 1\n", out)

    def test_secrets_are_masked_and_control_characters_dropped(self):
        token = "ghp_" + "a1B2" * 9
        self.log("a", self.row(f"cache with {token} \x1b[31mred"), self.row(f"{'x ' * 240}{token} cache", kind="assistant"), self.row("ok", kind="assistant"))
        for args in ((), ("--topic", "cache"), ("--session", "a")):
            with self.subTest(args):
                _, out = self.recall(*args)
                self.assertIn("[masked]", out)
                self.assertNotIn("a1B2", out)
                self.assertNotIn("\x1b", out)

    def test_topic_ranks_what_a_session_was_about_over_newer_mentions(self):
        edit = {"type": "tool_use", "name": "Edit", "input": {"file_path": str(self.repo / "src/cache.py")}}
        self.log("about", self.row("speed it up"), self.row("", kind="assistant", message={"content": [edit]}))
        self.log("mention", self.row("is the cache done?", timestamp="2026-06-03T10:00:00.000Z"))
        self.log("neither", self.row("fix the docs"))
        _, out = self.recall("--topic", "CACHE", "--limit", "1")
        self.assertIn("2 sessions on the topic, of 3", out)
        self.assertIn("### about", out)
        self.assertIn("- mention", out)
        self.assertNotIn("neither", out)

    def test_codex_sessions_of_this_repo_only(self):
        def codex(name, cwd, source="cli"):
            meta = {"type": "session_meta", "timestamp": STAMP, "payload": {"id": name, "cwd": str(cwd), "source": source}}
            said = {"type": "event_msg", "timestamp": STAMP, "payload": {"type": "user_message", "message": f"said in {name}"}}
            self.log(name, meta, said, folder="codex/sessions/2026/06/02")

        codex("ours", self.repo)
        codex("other", self.other)
        codex("headless", self.repo, "exec")
        codex("child", self.repo, {"subagent": {}})
        _, out = self.recall()
        self.assertIn("### ours (codex)", out)
        self.assertIn("said in ours", out)
        self.assertIn("1 sessions", out)

    def test_a_resumed_copy_adds_only_its_new_rows(self):
        first = self.row("original question")
        self.log("old", first)
        os.utime(self.tmp / "claude/projects/p/old.jsonl", (1_800_000_000, 1_800_000_000))
        self.log("copy", first, self.row("new question"))
        os.utime(self.tmp / "claude/projects/p/copy.jsonl", (1_800_000_100, 1_800_000_100))
        _, out = self.recall()
        self.assertEqual(out.count("original question"), 1)
        self.assertIn("new question", out)

    def test_timeline_keeps_the_agents_closing_message_per_turn(self):
        said = [self.row(t, kind="assistant") for t in ("looking", "found it")]
        self.log("abc", self.row("why does it fail?"), *said, self.row("fix it"))
        code, out = self.recall("--session", "ab")
        self.assertEqual(code, 0)
        self.assertIn("found it", out)
        self.assertNotIn("looking", out)
        self.assertEqual(self.recall("--session", "zz")[0], 1)

    def test_says_when_the_window_reaches_past_the_logs(self):
        self.log("a", self.row("hello there"))
        self.assertIn("LOGS START", self.recall("--since", "all")[1])

    def test_failed_gh_is_never_reported_as_no_prs(self):
        self.assertIn("NOT checked", r.live_prs(None, set(), None, "2026-06-01")[0])

    def test_live_state_names_unsaved_work_and_a_merged_pr(self):
        (self.repo / "notes.txt").write_text("x")
        branch = r.run("git", "branch", "--show-current")
        prs = [{"number": 7, "state": "MERGED", "headRefName": branch}]
        self.assertEqual(
            r.live_worktrees([str(self.repo)], prs),
            [f"- {self.repo} [{branch}]: 1 uncommitted (notes.txt), 0 commits on no remote; PR #7 merged"],
        )

    def test_outside_a_repo(self):
        os.chdir(self.other)
        self.assertEqual(self.recall()[0], 2)


if __name__ == "__main__":
    unittest.main()
