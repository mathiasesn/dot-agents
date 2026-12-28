#!/usr/bin/env python3
"""Tests for skills/recall/scripts/recall.py."""

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import recall as r

STAMP = "2026-06-02T10:00:00.000Z"
GH, TEMP = r.gh, r.TEMP  # the real ones: setUp replaces them
ASK = {"type": "tool_use", "id": "t1", "name": "AskUserQuestion", "input": {"questions": [{"question": "Drop the old table?"}]}}
OPEN = "ASKED, NOT ANSWERED: Drop the old table?"


def app(typed):
    """How Claude Code logs one of its own commands: name first."""
    name, _, args = typed[1:].partition(" ")
    return f"<command-name>/{name}</command-name>\n<command-message>{name}</command-message>\n<command-args>{args}</command-args>"


def skill(typed):
    """How it logs a skill or a custom command: message first."""
    name, _, args = typed[1:].partition(" ")
    return f"<command-message>{name}</command-message>\n<command-name>/{name}</command-name>" + (f"\n<command-args>{args}</command-args>" if args else "")


class RecallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.repo = self.tmp / "my repo"
        self.other = self.tmp / "my repo-other"
        self.other.mkdir()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        # Hooks and `git rebase -x` export GIT_DIR and friends: with them set, these tests change the real repo.
        for name in [k for k in os.environ if k.startswith("GIT_")]:
            del os.environ[name]
        os.environ.update({f"GIT_{who}_{k}": "t@localhost" for who in ("AUTHOR", "COMMITTER") for k in ("NAME", "EMAIL")})
        os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
        os.environ.update(CLAUDE_CONFIG_DIR=str(self.tmp / "claude"), CODEX_HOME=str(self.tmp / "codex"))
        os.environ.update(CLAUDE_CODE_SESSION_ID="current", CODEX_THREAD_ID="codex-current")
        self.git("init", "-q", str(self.other), cwd=self.tmp)
        self.git("init", "-q", "-b", "main", str(self.repo), cwd=self.tmp)
        self.git("remote", "add", "origin", "github.com:Me/App.git")
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.repo)
        self.count = 0
        r.ever_tracked.cache_clear()
        patch = mock.patch.object(r, "TEMP", (str(self.tmp / "temp"),))
        patch.start()
        self.addCleanup(patch.stop)
        self.fake_gh()  # never the real one

    def git(self, *args, cwd=None):
        done = subprocess.run(["git", *args], cwd=cwd or self.repo, check=True, capture_output=True, text=True)
        return done.stdout.strip()

    def commit(self, message, cwd=None):
        self.git("commit", "-q", "--allow-empty", "-m", message, cwd=cwd)
        return self.git("rev-parse", "HEAD", cwd=cwd)

    def row(self, text, kind="user", cwd=None, **extra):
        self.count += 1
        base = {"type": kind, "uuid": str(self.count), "timestamp": STAMP, "cwd": str(cwd or self.repo)}
        return {**base, "message": {"content": [{"type": "text", "text": text}]}, **extra}

    def log(self, name, *rows, folder="claude/projects/p"):
        path = self.tmp / folder / f"{name}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(x if isinstance(x, str) else json.dumps(x) for x in rows))

    def recall(self, *args, live=False):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = r.main(["--since", "2026-06-01", *([] if live else ["--no-live"]), *args])
        return code, out.getvalue() + err.getvalue()

    def codex(self, name, cwd, *events, source="cli", **meta):
        first = {"type": "session_meta", "timestamp": STAMP, "payload": {"id": name, "cwd": str(cwd), "source": source, **meta}}
        rows = events or [self.event("user_message", message=f"said in {name}")]
        self.log(name, first, *rows, folder="codex/sessions/2026/06/02")

    def event(self, kind, stamp=STAMP, **payload):
        return {"type": "event_msg", "timestamp": stamp, "payload": {"type": kind, **payload}}

    def fake_gh(self, mine=(), others=(), repo="me/app"):
        """Stub GitHub, honouring the author, the state, the branch, the number and the fields asked for."""
        calls = []

        def gh(*args):
            calls.append(args)
            fields = args[args.index("--json") + 1].split(",")
            if args[:2] == ("repo", "view"):
                return {"nameWithOwner": repo}
            if args[:2] == ("pr", "view"):
                found = [p for p in (*mine, *others) if str(p["number"]) == args[2]]
            else:
                found = [p for p in (mine if "@me" in args else (*mine, *others)) if "open" not in args or p["state"] == "OPEN"]
                found = [p for p in found if "--head" not in args or p["headRefName"] == args[args.index("--head") + 1]]
                if "--search" in args:
                    commit = args[args.index("--search") + 1]
                    found = [p for p in found if commit in {p["headRefOid"], *(c["oid"] for c in p["commits"])}]
                found = found[: int(args[args.index("--limit") + 1])]
            found = [{k: v for k, v in p.items() if k in fields} for p in found]
            return (found[0] if found else None) if args[1] == "view" else found

        patch = mock.patch.object(r, "gh", gh)
        patch.start()
        self.addCleanup(patch.stop)
        return calls

    def pr(self, number, state="MERGED", branch="", title="", **extra):
        base = {"number": number, "title": title or f"change {number}", "state": state, "isDraft": False, "headRefName": branch or f"b{number}"}
        base |= {"headRefOid": "0" * 40, "updatedAt": "2026-05-01T00:00:00Z", "author": {"login": "me"}, "commits": []}
        return {**base, "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN", "reviewDecision": "", "statusCheckRollup": [{"conclusion": "SUCCESS"}], **extra}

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
        self.assertIn("1 session", out)
        self.assertIn("asked here", out)
        self.assertIn("asked in a subfolder", out)
        for hidden in ("elsewhere", "too early", "subagent", "headless", "this very"):
            self.assertNotIn(hidden, out)

    def test_removed_worktree_is_tied_to_the_repo_by_its_prs(self):
        gone = self.tmp / "gone"
        link = {"type": "pr-link", "timestamp": STAMP, "prNumber": 7}
        self.log("mine", self.row("work in mine", cwd=gone), {**link, "prRepository": "me/app"})
        for name in ("theirs", "theirs too"):
            self.log(name, self.row("work in theirs", cwd=self.tmp / "gone-other"), {**link, "prRepository": "x/y"})
        self.log("both", self.row("work in both", cwd=gone), {**link, "prRepository": "me/app"}, {**link, "prRepository": "x/y"})
        _, out = self.recall()
        self.assertIn("work in mine", out)
        self.assertIn("PRs: #7", out)
        self.assertNotIn("work in theirs", out)
        self.assertNotIn("work in both", out)
        self.assertIn(f"{gone} (1 session, e.g. both)", out)
        self.assertIn("1 other gone folder", out)
        self.assertNotIn("more\n", out)
        # A folder that may be ours is not counted among the others as well.
        self.log("unlinked", self.row("no links", cwd=gone))
        self.assertIn("1 other gone folder", self.recall()[1])
        self.log("many", *({**row, "cwd": f"{gone}{n}"} for n in range(10) for row in (self.row("hi"), *({**link, "prRepository": repo} for repo in ("me/app", "x/y")))))
        self.assertIn("\n- and 1 more\n", self.recall()[1])
        # Asking for the session by id opens it, and says why it was left out.
        code, out = self.recall("--session", "both")
        self.assertEqual(code, 0)
        self.assertIn("work in both", out)
        self.assertIn("may be another repo's", out)

    def test_shows_decisions_and_where_it_ended(self):
        dialog = self.row("", toolUseResult={"answers": {"Which store?": "SQLite"}})
        self.log("a", self.row("build the cache"), dialog, self.row("1"), self.row("Shall I push it?", kind="assistant"))
        _, out = self.recall()
        self.assertIn("ANSWER: Which store? → SQLite", out)
        self.assertIn("agent's last words: Shall I push it?", out)
        self.assertNotIn("USER: 1\n", out)
        self.assertNotIn("after that", out)

    def test_secrets_are_masked_and_control_characters_dropped(self):
        token = "ghp_" + "a1B2" * 9
        self.log("a", self.row(f"cache with {token} \x1b[31mred"), self.row(f"{'x ' * 240}{token} cache", kind="assistant"), self.row("ok", kind="assistant"))
        for args in ((), ("--topic", "cache"), ("--session", "a")):
            with self.subTest(args):
                _, out = self.recall(*args)
                self.assertIn("[masked]", out)
                self.assertNotIn("a1B2", out)
                self.assertNotIn("\x1b", out)
        # Its lines are only joined after masking.
        self.log("a", self.row("password: |\n  blue horse\n  battery\nthen restart"))
        self.assertIn("USER: password [masked] then restart\n", self.recall()[1])

    def test_topic_ranks_what_a_session_was_about_over_newer_mentions(self):
        edit = {"type": "tool_use", "name": "Edit", "input": {"file_path": str(self.repo / "src/cache.py")}}
        self.log("about", self.row("speed it up"), self.row("", kind="assistant", message={"content": [edit]}))
        self.log("mention", self.row("is the cache done?", timestamp="2026-06-03T10:00:00.000Z"))
        self.log("neither", self.row("fix the docs"))
        _, out = self.recall("--topic", "CACHE", "--limit", "1")
        self.assertIn("2 sessions on the topic, of 3", out)
        self.assertIn("### about", out)
        self.assertIn("- mention", out)
        self.assertNotIn("### mention", out)
        self.assertNotIn("neither", out)

    def test_a_question_before_a_background_task_ends_is_kept(self):
        done = self.row("<task-notification>done</task-notification>", origin={"kind": "task-notification"}, timestamp="2026-06-02T10:01:30.000Z")
        asked = self.row(f"Merge it into main? {'Or wait. ' * 9}", kind="assistant", timestamp="2026-06-02T10:01:00.000Z")
        after = self.row("The tests passed.", kind="assistant", timestamp="2026-06-02T10:02:00.000Z")
        line = "06-02T10:01 agent may be asking: Merge it into main? Or wait."
        for name, rows, shown in [
            ("open", [asked, done, after], True),
            ("answered", [asked, done, after, self.row("yes, merge", timestamp="2026-06-02T10:03:00.000Z")], False),
            ("same turn", [asked, after], False),
            ("no question", [self.row("Looking.", kind="assistant"), done, after], False),
        ]:
            for args in ((), ("--limit", "0")):
                with self.subTest(name, args=args):
                    self.log("a", self.row("add the export", timestamp="2026-06-02T10:00:00.000Z"), *rows)
                    out = self.recall(*args)[1]
                    self.assertEqual(out.count(line), int(shown))
                    self.assertEqual("may be asking" in out, shown)
                    self.assertNotIn("left open here", out)
        self.log("a", self.row("add the export"), asked, done)
        self.assertIn("agent's last words: Merge it", self.recall()[1])
        self.log("a", self.row("add the export", timestamp="2026-05-02T10:00:00.000Z"), {**asked, "timestamp": "2026-05-02T10:01:00.000Z"}, done, after)
        self.assertNotIn("may be asking", self.recall()[1])
        # Other starts of a turn. A summary is written during one.
        for start, shown in [
            ({"turnOrigin": "scheduled", "isMeta": True}, True),
            ({"turnOrigin": "auto_continuation"}, True),
            ({"origin": {"kind": "auto-continuation"}, "isMeta": True}, True),
            ({"origin": {"kind": "peer"}, "isMeta": True}, True),
            ({"turnOrigin": "human", "isMeta": True}, False),
            ({"isMeta": True}, False),
            ({"turnOrigin": "task_notification", "isCompactSummary": True}, False),
        ]:
            with self.subTest(start):
                row = self.row("go on", timestamp="2026-06-02T10:01:30.000Z", promptSource="system", **start)
                self.log("a", self.row("add the export", timestamp="2026-06-02T10:00:00.000Z"), asked, row, after)
                self.assertEqual(line in self.recall()[1], shown)
                self.assertIn("agent: The tests passed.", self.recall("--session", "a")[1])
        # In order, and both when the last message asks too.
        self.log("a", self.row("add the export"), asked, done, after)
        self.assertIn("topic: 0 titles/branches/files/PRs, 1 message", self.recall("--topic", "into main")[1])
        self.assertRegex(self.recall("--session", "a")[1], r"USER: add the export\n.* agent: Merge it.*\n.* agent: The tests passed\.\n")
        self.log("a", self.row("add the export"), asked, done, {**after, "message": {"content": "Passed. Push?"}})
        self.assertEqual(self.recall("--limit", "0")[1].count("may be asking"), 2)
        self.log("a", self.row("add the export"), asked, done)
        self.assertEqual(self.recall("--limit", "0")[1].count("may be asking"), 1)
        # Answered in a fork.
        self.log("a", self.row("add the export"), asked, done, after)
        self.log("fork", asked, done, after, self.row("yes, merge", timestamp="2026-06-02T10:03:00.000Z"))
        self.age("a", 1_800_000_000)
        self.assertNotIn("may be asking", self.recall()[1])
        self.assertIn("agent: Merge it", self.recall("--session", "a")[1])

    def test_a_buried_question_is_cut_after_masking(self):
        done = self.row("<task-notification>done</task-notification>", origin={"kind": "task-notification"})
        for text, shown in [
            ("The csv is done. " + "So. " * 200 + "Merge it into main? Or wait for review.", r"asking: ….*Merge it into main\? Or wait for review\.\n"),
            ('password: "' + "horse " * 60 + '" Keep it?', r"asking: .*Keep it\?\n"),
            ('I set token = os.getenv("GH_TOKEN")\nor should I hardcode a default?', r"asking: I set token = os\.getenv.* or should I hardcode a default\?\n"),
            # Masking hides the rest of this line, its question too.
            ('Set token = a + "b". Merge it? I would. Bye', None),
        ]:
            with self.subTest(text[:20]):
                self.log("a", self.row("add the export"), self.row(text, kind="assistant"), done, self.row("Tests passed.", kind="assistant"))
                out = self.recall()[1]
                self.assertNotIn("horse", out)
                self.assertRegex(out, shown) if shown else self.assertNotIn("may be asking", out)
        # All of the message is still searched.
        self.log("a", self.row("add the export"), self.row("The csv is done. " + "So. " * 200 + "Merge it?", kind="assistant"), done, self.row("Tests passed.", kind="assistant"))
        self.assertIn("agent on the topic: The csv is done.", self.recall("--topic", "csv")[1])
        self.assertIn("agent: The csv is done.", self.recall("--session", "a", "--topic", "csv")[1])

    def test_why_a_tool_call_was_rejected_is_shown(self):
        said = "The user doesn't want to proceed with this tool use. To tell you how to proceed, the user said:\nsquash them first"
        call = self.row("", kind="assistant", message={"content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}]})
        for result, shown in [
            ({"is_error": True, "content": said}, True),
            ({"is_error": True, "content": "The user doesn't want to proceed with this tool use."}, False),
            ({"is_error": True, "content": f"a.log: {said}"}, False),
            ({"is_error": False, "content": said}, False),
            ({"is_error": True, "content": said.replace("squash them first", "[From the app, not the user: a message is waiting]")}, False),
        ]:
            rejected = self.row("", message={"content": [{"type": "tool_result", "tool_use_id": "t1", **result}]})
            self.log("a", self.row("ship it"), call, rejected)
            for args in ((), ("--session", "a")):
                with self.subTest(result, args=args):
                    out = self.recall(*args)[1]
                    self.assertEqual("USER: (rejected Bash) squash them first" in out, shown)
                    self.assertEqual("rejected" in out, shown)
        # Turning down a command of /recall itself does not make its brief the last words.
        rejected = self.row("", message={"content": [{"type": "tool_result", "tool_use_id": "t1", "is_error": True, "content": said}]})
        self.log("a", self.row("ship it"), self.row("Should I push?", kind="assistant"), self.row(skill("/recall")), call, rejected, self.row("Brief.", kind="assistant"))
        self.assertIn("agent's last words: Should I push?", self.recall()[1])

    def test_only_edited_files_are_listed(self):
        used = [{"type": "tool_use", "name": n, "input": {"file_path": str(self.repo / f"{n}.py")}} for n in ("Read", "Edit")]
        self.log("a", self.row("look"), self.row("", kind="assistant", message={"content": used}))
        self.assertIn("edited: Edit.py\n", self.recall()[1])

    def test_a_codex_sessions_branch_is_shown(self):
        self.codex("cx", self.repo, git={"branch": "feat/x"})
        self.assertIn("branches: feat/x\n", self.recall()[1])

    def test_topic_keeps_the_agents_last_message_on_it(self):
        said = [self.row(t, kind="assistant") for t in ("cache one", "cache two", "docs done", "bye")]
        self.log("a", self.row("speed up the cache"), *said, self.row("is the cache ok?"))
        self.assertIn("agent on the topic: cache two\n", self.recall("--topic", "cache")[1])
        out = self.recall("--session", "a", "--topic", "cache")[1]
        self.assertIn("agent: cache two\n", out)
        for absent in ("cache one", "docs done"):
            self.assertNotIn(absent, out)

    def test_topic_keeps_every_turn_apart(self):
        rows = []
        for did in ("chose CSV", "used a queue", "removed the queue"):
            rows += [self.row("looking at the export", kind="assistant"), self.row(f"export: {did}", kind="assistant"), self.row("yes do that")]
        self.log("a", self.row("start on it"), *rows)
        self.codex("cx", self.repo, *(self.event(k, message=m) for m in ("one", "two") for k, m in (("agent_message", f"export looked {m}"), ("agent_message", f"export done {m}"), ("user_message", "go on"))))
        out = self.recall("--session", "a", "--topic", "export")[1]
        self.assertEqual([*re.findall("agent: (.*)", out)], ["export: chose CSV", "export: used a queue", "export: removed the queue"])
        out = self.recall("--session", "cx", "--topic", "export")[1]
        self.assertEqual([*re.findall("agent: (.*)", out)], ["export done one", "export done two"])

    def test_a_listed_session_shows_where_the_topic_is(self):
        long = "the zebra is done. " + "So. " * 200
        summary = self.row("the zebra plan", isCompactSummary=True)
        for rows, shown in [
            ([self.row(long, kind="assistant")], "agent on the topic: the zebra is done."),
            ([summary, self.row("bye", kind="assistant")], "summary on the topic: the zebra plan\n"),
            ([self.row("zebra one", kind="assistant"), self.row("go on"), self.row("zebra two", kind="assistant")], "agent on the topic: zebra one\n"),
            ([self.row("the zebra is done", kind="assistant")], None),
        ]:
            with self.subTest(shown):
                self.log("a", self.row("start"), *rows)
                out = self.recall("--topic", "zebra")[1]
                self.assertIn(shown or "last words: the zebra is done", out)
                self.assertEqual("on the topic: " in out, shown is not None)

    def test_the_reply_marker_is_not_put_on_an_older_question(self):
        ask = {"type": "tool_use", "id": "t1", "name": "AskUserQuestion", "input": {"questions": [{"question": "Drop the old table?"}]}}
        asked = self.row("", kind="assistant", timestamp="2026-05-20T10:00:00.000Z", message={"content": [ask]})
        last = self.row("Merged it.", kind="assistant")
        self.log("orig", asked, last)
        self.log("fork", last, self.row("thanks a lot"))
        self.age("orig", 1_800_000_000)
        out = self.recall("--session", "orig")[1]
        self.assertIn("ASKED, NOT ANSWERED: Drop the old table?", out)
        self.assertIn("agent (the session went on elsewhere): Merged it.", out)

    def test_topic_leaves_room_for_the_users_messages(self):
        rows = []
        for turn in range(12):
            rows += [self.row(f"ask {turn} about the test"), self.row("test " * 200, kind="assistant"), self.row("go on")]
            rows += [self.row("test " * 200, kind="assistant"), self.row("bye", kind="assistant"), self.row("test " * 900, isCompactSummary=True)]
        self.log("a", *rows)
        out = self.recall("--session", "a", "--topic", "test")[1]
        self.assertEqual(out.count("USER: ask"), 12)
        self.log("b", self.row("start"), self.row(f"First. {'x' * 600}", kind="assistant"))
        self.assertIn("agent: First.", self.recall("--session", "b")[1])
        self.assertNotIn("left out", out)

    def test_the_answer_to_recall_is_not_the_sessions_last_words(self):
        asked = self.row("Should I push it?", kind="assistant")
        brief = self.row("Brief: all is well.", kind="assistant")
        self.log("a", self.row("add the export"), asked, self.row(skill("/recall")), brief)
        self.log("only", self.row(skill("/recall")), brief)
        out = self.recall()[1]
        self.assertIn("agent's last words: Should I push it?", out)
        self.assertNotIn("Brief", out)
        self.assertNotIn("### only", out)
        # What follows a reply or a background task is about the session's own work again.
        replies = (
            self.row("yes", cwd=self.other),
            self.row("", toolUseResult={"answers": {"Which?": "SQLite"}}),
            self.row("done", origin={"kind": "task-notification"}, promptSource="system"),
            self.row("look at this", origin={"kind": "peer"}, promptSource="system", isMeta=True),
        )
        for reply in replies:
            with self.subTest(reply):
                self.log("a", self.row("add the export"), asked, self.row(skill("/recall")), brief, reply, self.row("Did it.", kind="assistant"))
                self.assertIn("Did it.", self.recall()[1])
        # A background task that ends while the brief is being written does not end the brief.
        ended = self.row("", kind="attachment", attachment={"type": "queued_command", "commandMode": "task-notification", "prompt": "done"})
        # Nor does approving a blocked command.
        approved = self.row("go on", origin={"kind": "auto-continuation"}, promptSource="system", isMeta=True)
        for between in (ended, approved, {**approved, "turnOrigin": "auto_continuation"}):
            with self.subTest(between):
                self.log("a", self.row("add the export"), asked, self.row(skill("/recall")), between, self.row("Brief two.", kind="assistant"))
                self.assertIn("agent's last words: Should I push it?", self.recall()[1])
        for typed in ("$recall", "[$recall](/x/SKILL.md) the export", "/recall"):
            with self.subTest(typed):
                self.codex("cdx", self.repo, self.event("user_message", message="migrate it"), self.event("agent_message", message="Drop it?"),
                           self.event("user_message", message=typed), self.event("agent_message", message="Codex brief."))
                self.assertIn("agent's last words: Drop it?", self.recall()[1])
        self.log("a", self.row("add the export"), asked, self.row(skill("/recall"), cwd=self.other))
        self.assertIn("agent's last words: Should I push it?", self.recall()[1])
        self.log("a", self.row("add the export"), asked, self.row(skill("/recall")), brief, self.row("push"), self.row("Pushed.", kind="assistant"))
        self.assertIn("agent's last words: Pushed.", self.recall()[1])

    def test_a_codex_reply_can_be_only_an_image(self):
        asked = self.event("agent_message", message="Drop it?")
        for images in ({"images": ["x"]}, {"local_images": ["x"]}):
            with self.subTest(images):
                self.codex("cdx", self.repo, self.event("user_message", message="migrate it"), asked, self.event("user_message", message="", **images))
                out = self.recall()[1]
                self.assertIn("USER: [attachment]", out)
                self.assertNotIn("may be asking", self.recall("--limit", "0")[1])

    def test_a_tool_call_without_input_does_not_stop_the_brief(self):
        calls = [{"type": "tool_use", "id": name, "name": name} for name in ("Edit", "AskUserQuestion")]
        self.log("a", self.row("hello there"), {**self.row("", kind="assistant"), "message": {"content": calls}},
                 {**self.row(""), "message": {"content": [{"type": "tool_result", "tool_use_id": "AskUserQuestion", "is_error": True, "content": "no"}]}})
        self.assertIn("hello there", self.recall()[1])

    def test_a_topic_leaves_out_prs_of_sessions_that_only_mention_it(self):
        link = {"type": "pr-link", "timestamp": STAMP, "prNumber": 7, "prRepository": "me/app", "prUrl": "https://github.com/me/app/pull/7"}
        self.log("a", self.row("rename the logger"), link, self.row("then the csv"))
        with mock.patch.object(r, "fetch_prs", return_value=[self.pr(7), self.pr(9, "OPEN")]):
            for args, listed in (((), True), (("--topic", "csv"), False), (("--topic", "#7"), True), (("--topic", "change"), True)):
                with self.subTest(args):
                    out = self.recall(*args, live=True)[1]
                    self.assertEqual("- #7 " in out, listed)
                    self.assertEqual("without the topic in their title or branch: #7, #9" in out, args == ("--topic", "csv"))
            # The only PR of a session about the topic is on it too. One of many may not be.
            for links, listed in (([link], True), ([link, {**link, "prNumber": 8}], False)):
                with self.subTest(links=len(links)):
                    self.log("a", self.row("go", gitBranch="csv"), *links)
                    self.assertEqual("- #7 " in self.recall("--topic", "csv", live=True)[1], listed)
        self.log("a", self.row("go", gitBranch="HEAD"))
        self.assertNotIn("branches:", self.recall()[1])

    def test_a_line_after_a_secret_is_not_masked_with_it(self):
        said = "Set --password hunter2\nand pushed fix/login. Should I open the PR?"
        self.log("a", self.row(said), self.row(said, kind="assistant"))
        shown = "Set --password [masked] and pushed fix/login. Should I open the PR?"
        for args in ((), ("--topic", "pushed"), ("--session", "a"), ("--limit", "0")):
            with self.subTest(args):
                self.assertIn(shown, self.recall(*args)[1])
                self.assertNotIn("hunter2", self.recall(*args)[1])
                self.assertNotRegex(self.recall(*args)[1], r"\[masked\]\W*\n")
        self.log("a", self.row("hello"), {"type": "ai-title", "aiTitle": said})
        self.assertIn(f"  {shown}\n", self.recall()[1])

    def test_a_topic_can_be_the_name_of_a_secret(self):
        self.log("a", self.row("the login token is expired after an hour, send it as --api-key abc"))
        for topic in ("token", "api.key"):
            with self.subTest(topic):
                self.assertIn("1 session on the topic, of 1", self.recall("--topic", topic)[1])

    def test_a_topic_shows_what_was_said_in_the_middle(self):
        talk = [self.row(f"message {i}") for i in range(4)]
        self.log("a", self.row("start"), self.row("use sqlite for the cache"), self.row("the cache is keyed by path", kind="assistant"), *talk, self.row("all done", kind="assistant"))
        out = self.recall("--topic", "cache")[1]
        self.assertIn("USER: use sqlite for the cache\n", out)
        self.assertIn("agent on the topic: the cache is keyed by path\n", out)
        self.assertIn("(1 more user message)", out)
        self.log("a", *(self.row(f"cache {i}") for i in range(12)), self.row("bye now"))
        out = self.recall("--topic", "cache")[1]
        self.assertEqual(re.findall(r"USER: cache (\d+)", out), ["0", "7", "8", "9", "10", "11"])

    def test_codex_sessions_of_this_repo_only(self):
        self.codex("ours", self.repo)
        self.codex("other", self.other)
        self.codex("headless", self.repo, source="exec")
        self.codex("child", self.repo, source={"subagent": {}})
        self.codex("codex-current", self.repo)
        _, out = self.recall()
        self.assertIn("### ours (codex)", out)
        self.assertIn("said in ours", out)
        self.assertIn("1 session", out)

    def test_codex_window_folder_changes_and_edited_files(self):
        patch = {"success": True, "changes": {str(self.repo / "src/cache.py"): {}, str(self.tmp / "scratch.py"): {}}}
        self.codex(
            "cx",
            self.repo,
            self.event("user_message", "2026-05-01T10:00:00.000Z", message="asked too early"),
            self.event("user_message", message="asked here<system-reminder>noise</system-reminder>"),
            self.event("patch_apply_end", **patch),
            self.event("patch_apply_end", success=False, changes={str(self.repo / "failed.py"): {}}),
            {"type": "turn_context", "timestamp": STAMP, "payload": {"cwd": str(self.other)}},
            self.event("user_message", message="asked elsewhere"),
        )
        _, out = self.recall("--topic", r"src/cache\.py")
        self.assertIn("1 session on the topic, of 1", out)
        self.assertIn("edited: src/cache.py\n", out)
        self.assertIn("asked here\n", out)
        self.assertNotIn("too early", out)
        self.assertNotIn("elsewhere", out)

    def test_codex_work_in_a_removed_folder_is_shown_or_counted(self):
        self.codex("linked", self.tmp / "gone-a", git={"repository_url": "https://github.com/me/app.git"})
        self.codex("unlinked", self.tmp / "gone-b", git={})
        moved = {"type": "turn_context", "timestamp": STAMP, "payload": {"cwd": str(self.other)}}
        self.codex("moved", self.repo, self.event("user_message", message="asked here"), moved, self.event("agent_message", message="work elsewhere"), git={"repository_url": "https://github.com/me/app.git"})
        _, out = self.recall()
        self.assertIn("said in linked", out)
        self.assertIn("matched by its remote", out)
        self.assertNotIn("said in unlinked", out)
        self.assertNotIn("work elsewhere", out)
        self.assertIn("1 other gone folder", out)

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

    def test_timeline_topic_and_size_cap(self):
        self.log("abc", *(self.row(f"message {i} {'x' * 400}") for i in range(60)), self.row(f"{'y ' * 500}the cache is broken"))
        _, out = self.recall("--session", "abc")
        self.assertIn("of them the user's; narrow with --topic)", out)
        self.assertLess(len(out), r.TIMELINE_CHARS + 1000)
        for args in (("--topic", "cache", "--session", "abc"), ("--topic", "cache")):
            with self.subTest(args):
                self.assertIn("the cache is broken", self.recall(*args)[1])
        self.assertNotIn("message 5", self.recall("--topic", "cache", "--session", "abc")[1])
        self.assertIn("of them the user's; use a narrower --topic)", self.recall("--topic", "message", "--session", "abc")[1])

    def test_background_tasks_do_not_crowd_out_the_users_messages(self):
        done = self.row("<task-notification>done</task-notification>", origin={"kind": "task-notification"})
        turns = [r for i in range(30) for r in (done, self.row(f"task {i} {'x' * 600}", kind="assistant"))]
        self.log("a", self.row("add the CSV export"), *turns)
        out = self.recall("--session", "a")[1]
        self.assertRegex(out, r"\(8 entries left out, 0 of them the user's; narrow with --topic\)\n.* USER: add the CSV export\n.* agent: ")
        self.assertIn("task 29 ", out)
        self.assertNotIn("task 1 ", out)
        answer = self.row("", toolUseResult={"answers": {"Which format?": "CSV"}})
        ask = {"type": "tool_use", "id": "t1", "name": "AskUserQuestion", "input": {"questions": [{"question": "Drop the old table?"}]}}
        self.log("c", answer, self.row("", kind="assistant", message={"content": [ask]}), *turns)
        out = self.recall("--session", "c")[1]
        self.assertIn("ANSWER: Which format? → CSV", out)
        self.assertIn("ASKED, NOT ANSWERED: Drop the old table?", out)
        # Every message of the user that fits is shown, before any other of the agent.
        self.log("d", *(self.row(f"{who} {i} {'x' * width}", kind=who) for i in range(40) for who, width in (("user", 280), ("assistant", 600))))
        self.assertEqual(self.recall("--session", "d")[1].count(" USER: "), 40)
        # Nor do many messages of the user hide where the work stopped.
        self.log("b", *(self.row(f"ask {i} {'x' * 480}") for i in range(60)), self.row(f"{'x' * 600} All merged.", kind="assistant"))
        out = self.recall("--session", "b")[1]
        self.assertIn("ask 59 ", out)
        self.assertIn("x All merged.", out)
        self.assertGreater(out.count(" USER: ask"), 22)
        self.assertLess(len(out), r.TIMELINE_CHARS + 1000)

    def test_a_password_given_in_a_dialog_is_masked(self):
        ask = {"type": "tool_use", "id": "t1", "name": "AskUserQuestion", "input": {"questions": [{"question": "What is the DB password?"}]}}
        for question, answer, shown in [
            ("What is the DB password?", "hunter2zz", "[masked]"),
            ("What is the DB password?", "ask Bob in room 12", "ask Bob in room 12"),
            ("What is the DB Password?", "option2b with rotation", "option2b with rotation"),
            ("What is the DB Password?", "hunter2zz", "[masked]"),
            ("What is the DB password?", "hunter2z", "[masked]"),
            ("What is the DB password?", "option2", "option2"),
            ("Which token id?", "12345678", "12345678"),
            ("What is the DB password?", "Rotate-it", "Rotate-it"),
            ("Which branch?", "feature12", "feature12"),
        ]:
            with self.subTest(question, answer=answer):
                self.log("a", self.row("go"), self.row("", toolUseResult={"answers": {question: answer}}))
                self.assertIn(f"ANSWER: {question} → {shown}\n", self.recall()[1])
        options = [{"question": "Which token format?", "options": [{"label": "SHA256-HMAC"}]}]
        for label, shown in (("SHA256-HMAC", "SHA256-HMAC"), ("hunter2zz", "[masked]")):
            self.log("a", self.row("go"), self.row("", toolUseResult={"questions": options, "answers": {"Which token format?": label}}))
            self.assertIn(f"ANSWER: Which token format? → {shown}\n", self.recall()[1])
        said = "The user doesn't want to proceed. To tell you how to proceed, the user said:\nhunter2zz"
        result = {"type": "tool_result", "tool_use_id": "t1", "is_error": True, "content": said}
        self.log("a", self.row("go"), self.row("", kind="assistant", message={"content": [ask]}), self.row("", message={"content": [result]}))
        self.assertIn("ANSWER: What is the DB password? → [masked]\n", self.recall()[1])

    def test_the_end_of_a_summary_is_left_out(self):
        summary = "7. Pending Tasks:\n - ship it\n\nIf you need specific details from before compaction (code), read the log"
        self.log("a", self.row("go"), self.row(summary, isCompactSummary=True))
        self.assertRegex(self.recall("--session", "a")[1], r"SUMMARY: 7\. Pending Tasks: - ship it(\n|$)")

    def test_work_after_recall_is_the_sessions_own_again(self):
        edit = {"type": "tool_use", "id": "t1", "name": "Edit", "input": {"file_path": str(self.repo / "a.py")}}
        outside = {**edit, "input": {"file_path": "/elsewhere/a.py"}}
        ci = self.row("<ci-monitor-event>failed</ci-monitor-event>", turnOrigin="auto_continuation", promptSource="sdk", entrypoint="claude-desktop")
        for command, row, shown in [
            ("/recall", ci, True),
            ("/recall the export and fix it", self.row("", kind="assistant", message={"content": [edit]}), True),
            ("/recall", self.row("", kind="assistant", message={"content": [outside]}), False),
        ]:
            with self.subTest(command, shown=shown):
                self.log("a", self.row("add it"), self.row("Which format?", kind="assistant"), self.row(skill(command)), row, self.row("Fixed. Push it?", kind="assistant"))
                out = self.recall()[1]
                self.assertEqual("agent's last words: Fixed. Push it?" in out, shown)
                self.assertEqual("USER: /recall the export and fix it" in out, "fix" in command)
        # Only the /recall before the edit asked for it.
        fix = self.row(skill("/recall the export and fix it"))
        self.log("a", self.row("add it"), self.row(skill("/recall")), self.row("Brief.", kind="assistant"), fix, self.row("", kind="assistant", message={"content": [edit]}))
        out = self.recall()[1]
        self.assertIn("USER: /recall the export and fix it", out)
        self.assertNotRegex(out, r"USER: /recall(\n|$)")
        # An edit outside /recall ends no turn.
        self.log("a", self.row("add it"), self.row("Looking. Ok?", kind="assistant"), self.row("", kind="assistant", message={"content": [edit]}), self.row("Done.", kind="assistant"))
        out = self.recall("--session", "a")[1]
        self.assertNotIn("Looking", out)
        self.assertIn("agent: Done.", out)

    def test_what_is_said_in_a_scratch_folder_counts(self):
        scratch, hub, moved, bare = (self.tmp / name for name in ("scratch", "hub", "moved", "x.git"))
        (scratch / ".git").mkdir(parents=True)  # an empty one is no repo
        (moved / "sub").mkdir(parents=True)
        (moved / ".git").write_text("gitdir: /gone")
        self.git("init", "-q", "--bare", str(hub / ".bare"), cwd=self.tmp)
        self.git("init", "-q", "--bare", str(bare), cwd=self.tmp)
        gone, removed = self.tmp / "temp/gone", self.tmp / "my repo-old"
        turn = lambda cwd: {"type": "turn_context", "timestamp": STAMP, "payload": {"cwd": str(cwd)}}  # noqa: E731
        link = {"type": "pr-link", "prNumber": 1, "prRepository": "me/app", "cwd": str(removed), "timestamp": STAMP}
        for start, folder, shown in [
            (self.repo, scratch, True),
            (self.repo, gone, True),
            (removed, scratch, True),
            (removed, gone, True),
            (self.tmp, scratch, False),
            (self.tmp, gone, False),
            (self.repo, self.other, False),
            (self.repo, hub, False),
            (self.repo, bare, False),
            (self.repo, moved / "sub", False),
        ]:
            with self.subTest(start=start.name, folder=folder.name):
                self.log("cdx", folder="codex/sessions/2026/06/02")
                self.log("a", self.row("fix my shell", cwd=start), self.row("add it"), self.row("Push it?", kind="assistant", cwd=folder), *[link] * (start == removed))
                out = self.recall()[1]
                self.assertEqual("agent's last words: Push it?" in out, shown)
                self.assertEqual("fix my shell" in out, start != self.tmp)
                self.assertNotIn("gone folder", out if shown else "")
                self.log("a")
                git = {"git": {"repository_url": "github.com:me/app"}} if start == removed else {}
                said = [self.event("user_message", message="fix my shell"), turn(self.repo), self.event("user_message", message="add it")]
                self.codex("cdx", start, *said, turn(folder), self.event("agent_message", message="Push it?"), **git)
                out = self.recall()[1]
                self.assertEqual("agent's last words: Push it?" in out, shown)
                self.assertEqual("fix my shell" in out, start != self.tmp)
                self.assertNotIn("gone folder", out if shown else "")

    def test_a_removed_scratch_folder_is_not_named_as_left_out(self):
        gone = self.tmp / "temp/gone"
        links = [{"type": "pr-link", "prNumber": 1, "prRepository": repo, "cwd": str(self.repo), "timestamp": STAMP} for repo in ("me/app", "x/y")]
        self.log("a", self.row("add it"), self.row("Push it?", kind="assistant", cwd=gone), *links)
        out = self.recall()[1]
        self.assertIn("agent's last words: Push it?", out)
        self.assertNotIn(str(gone), out)

    def test_a_removed_temp_clone_of_another_repo_is_left_out(self):
        gone = self.tmp / "temp/gone"
        link = lambda repo: {"type": "pr-link", "prNumber": 1, "prRepository": repo, "cwd": str(self.repo), "timestamp": STAMP}  # noqa: E731
        for repos, branch, shown in [
            (["x/y"], "their-feature", False),
            (["me/app", "x/y"], "their-feature", False),
            (["x/y"], "HEAD", True),  # how a folder without a repo is logged
            (["x/y"], "", True),
            (["me/app"], "my-feature", True),
            ([], "my-feature", True),
        ]:
            with self.subTest(repos=repos, branch=branch):
                self.log("a", self.row("add it"), self.row("Push it?", kind="assistant", cwd=gone, gitBranch=branch), *map(link, repos))
                out = self.recall()[1]
                self.assertEqual("Push it?" in out, shown)
                self.assertEqual("gone folder" in out.lower(), not shown)
                self.assertEqual(f"{gone} (1 session" in out, "me/app" in repos and not shown)
                self.assertNotIn("their-feature", out)
        # One that still exists can be checked: it holds no repo, whatever branch was logged.
        gone.mkdir(parents=True)
        r.in_no_repo.cache_clear()
        self.addCleanup(r.in_no_repo.cache_clear)
        self.log("a", self.row("add it"), self.row("Push it?", kind="assistant", cwd=gone, gitBranch="old"), link("x/y"))
        self.assertIn("Push it?", self.recall()[1])

    def test_a_scratch_folder_counts_only_in_a_codex_session_of_this_repo(self):
        scratch = self.tmp / "scratch"
        scratch.mkdir()
        turn = {"type": "turn_context", "timestamp": STAMP, "payload": {"cwd": str(scratch)}}
        for start, remote, shown in [
            (self.tmp / "my repo-old", "me/app", True),
            (self.tmp / "my repo-old", "x/y", False),
            (self.tmp, "me/app", False),
        ]:
            with self.subTest(start=start.name, remote=remote):
                self.codex("cdx", start, turn, self.event("agent_message", message="Push it?"), git={"repository_url": f"github.com:{remote}"})
                self.assertEqual("Push it?" in self.recall()[1], shown)

    def test_the_real_temp_folders(self):
        with mock.patch.object(r, "TEMP", TEMP):
            for folder in (tempfile.gettempdir(), "/tmp", "/private/tmp", "/var/tmp"):
                with self.subTest(folder):
                    self.assertTrue(r.in_no_repo(f"{folder}/recall-test-no-such-folder"))

    def test_codex_words_in_a_removed_folder_are_not_shown(self):
        moved = {"type": "turn_context", "timestamp": STAMP, "payload": {"cwd": str(self.tmp / "gone")}}
        self.codex("cdx", self.repo, self.event("user_message", message="add it"), moved, self.event("agent_message", message="Push it?"))
        out = self.recall()[1]
        self.assertNotIn("Push it?", out)
        self.assertIn("1 other gone folder left out", out)

    def test_recall_then_something_else_is_a_request(self):
        for command, shown in (
            ("/recall x, then rebase it", True),
            ("/recall x\nthen rebase it", True),
            ("/recall x. Then rebase it", True),
            ("/recall x and then rebase it", True),
            ("/recall what I did since then", False),
            ("/recall what we did then", False),
            ("/recall x, authentication", False),
        ):
            with self.subTest(command):
                self.log("a", self.row("add it"), self.row("Which format?", kind="assistant"), self.row(skill(command)), self.row("Rebased. Force-push?", kind="assistant"))
                self.assertEqual("agent's last words: Rebased. Force-push?" in self.recall()[1], shown)

    def test_codex_work_after_recall_is_the_sessions_own_again(self):
        asked = self.event("user_message", message="$recall the export and fix it")
        said = self.event("agent_message", message="Fixed. Push it?")
        for name, success, shown in (("a.py", True, True), ("a.py", False, False), ("/elsewhere/a.py", True, False)):
            with self.subTest(name, success=success):
                self.codex("cdx", self.repo, self.event("user_message", message="add it"), self.event("agent_message", message="Which format?"), asked, self.event("patch_apply_end", success=success, changes={name: {}}), said)
                out = self.recall()[1]
                self.assertEqual("agent's last words: Fixed. Push it?" in out, shown)
                self.assertEqual("USER: $recall the export and fix it" in out, shown)

    def test_codex_last_words_before_the_agent_went_on_in_another_folder(self):
        asked, moved = self.event("agent_message", message="Shall I start?"), {"type": "turn_context", "timestamp": STAMP, "payload": {"cwd": str(self.other)}}
        done, brief = self.event("agent_message", message="Done."), self.event("user_message", message="$recall")
        for rows, marked in (([moved, done], True), ([moved], False), ([moved, brief, done], False)):
            with self.subTest(marked=marked, rows=len(rows)):
                self.codex("cdx", self.repo, self.event("user_message", message="export it"), asked, *rows)
                out = self.recall()[1]
                self.assertIn(f"agent's last words{' (the session went on elsewhere)' if marked else ''}: Shall I start?", out)
                self.assertNotIn("Done.", out)
                self.assertEqual("may be asking: Shall I start?" in self.recall("--limit", "0")[1], not marked)

    def test_last_words_before_the_agent_went_on_in_another_folder(self):
        asked, away = self.row("Shall I start?", kind="assistant"), self.row("Done.", kind="assistant", cwd=self.other)
        tool = self.row("", kind="assistant", cwd=self.other)
        for rows, shown in [
            ([asked, away], "agent's last words (the session went on elsewhere): Shall I start?"),
            ([asked, tool], "agent's last words: Shall I start?"),
            ([asked, away, self.row("Back here.", kind="assistant")], "agent's last words: Back here."),
            ([asked, self.row(skill("/recall")), away], "agent's last words: Shall I start?"),
            ([asked, self.row(skill("/recall"), cwd=self.other), away], "agent's last words: Shall I start?"),
            ([asked, self.row(skill("/recall"), cwd=self.other), self.row("Brief.", kind="assistant")], "agent's last words: Shall I start?"),
        ]:
            with self.subTest(shown):
                self.log("a", self.row("export it"), *rows)
                self.assertIn(shown, self.recall()[1])
        self.log("a", self.row("export it"), asked, away)
        out = self.recall("--limit", "0")[1]
        self.assertNotIn("may be asking", out)
        self.assertNotIn("Done.", out)
        # A wakeup after that work buries nothing.
        woken = self.row("check", isMeta=True, turnOrigin="scheduled")
        for rows in ([away, woken, away], [woken, away], [away, woken, self.row("All done.", kind="assistant")]):
            self.log("a", self.row("export it"), asked, *rows)
            self.assertNotIn("may be asking", self.recall()[1])

    def test_only_the_newest_buried_questions_are_listed(self):
        woken = self.row("check", isMeta=True, turnOrigin="scheduled")
        for count, left in ((3, None), (5, "(2 earlier messages that may ask something: --session a)")):
            rows = [r for i in range(count) for r in (self.row(f"Restart {i}?", kind="assistant"), woken)]
            self.log("a", self.row("watch it"), *rows, self.row("All fine.", kind="assistant"))
            for args in ((), ("--limit", "0")):
                with self.subTest(count, args=args):
                    out = self.recall(*args)[1]
                    self.assertEqual(out.count("may be asking"), 3)
                    self.assertIn(f"Restart {count - 1}?", out)
                    self.assertEqual("earlier messages that may ask" in out, left is not None)
                    self.assertIn(left or "", out)

    def test_a_buried_question_far_from_the_end_is_in_the_timeline(self):
        woken = self.row("check", isMeta=True, turnOrigin="scheduled")
        for size, shown in ((900, True), (100, False)):
            with self.subTest(size):
                asked = self.row("Delete the bucket? " + "x" * size, kind="assistant")
                self.log("a", self.row("watch it"), asked, woken, self.row("All fine.", kind="assistant"))
                out = self.recall("--session", "a")[1]
                self.assertEqual(out.count("Delete the bucket?"), 1)
                self.assertEqual("agent may be asking: Delete the bucket?" in out, shown)
        # Only the message that asks it gets the line, not one that quotes it.
        asked = self.row("Delete the bucket? " + "x" * 900, kind="assistant")
        quoted = self.row("Delete the bucket? " + "x" * 900 + " It said that.", timestamp="2026-06-02T09:00:00.000Z")
        self.log("a", quoted, self.row("Delete the bucket? " + "x" * 900 + " Done.", kind="assistant", timestamp="2026-06-02T09:01:00.000Z"), self.row("ok", timestamp="2026-06-02T09:02:00.000Z"), asked, woken, self.row("Fine.", kind="assistant"))
        self.assertEqual(self.recall("--session", "a")[1].count("may be asking"), 1)
        self.log("a", self.row("Delete the bucket? " + "x" * 900), asked, woken, self.row("Fine.", kind="assistant"))
        self.assertEqual(self.recall("--session", "a")[1].count("may be asking"), 1)
        # A long dialog question keeps its own label.
        ask = {"type": "tool_use", "id": "t1", "name": "AskUserQuestion", "input": {"questions": [{"question": "Which one? " + "x" * 900}]}}
        self.log("a", self.row("go"), self.row("", kind="assistant", message={"content": [ask]}))
        self.assertNotIn("may be asking", self.recall("--session", "a")[1])
        # The same with lines and code around it, and on a topic.
        long = "Checked the bucket.\n\n" * 20 + "```\nls\n```\n\nDelete the bucket?\n\n" + "- a file\n" * 200
        self.log("a", self.row("watch it"), self.row(long, kind="assistant"), woken, self.row("All fine.", kind="assistant"))
        for args in ((), ("--topic", "Checked")):
            with self.subTest(args):
                self.assertRegex(self.recall("--session", "a", *args)[1], r"agent may be asking: [^\n]*Delete the bucket\?")
        # One that was answered, or that the agent moved on from, is not open.
        for rows in ([woken, self.row("yes")], [self.row("yes")]):
            self.log("a", self.row("watch it"), self.row("Delete the bucket? " + "x" * 900, kind="assistant"), *rows)
            self.assertNotIn("may be asking", self.recall("--session", "a")[1])

    def test_a_summary_that_quotes_the_end_text_is_kept(self):
        end = "If you need specific details from before compaction"
        self.log("a", self.row("go"), self.row(f"3. Files: END = '{end}'\n7. Pending Tasks:\n - ship it\n\n{end}, read the log", isCompactSummary=True))
        self.assertRegex(self.recall("--session", "a")[1], r"SUMMARY: 7\. Pending Tasks: - ship it(\n|$)")

    def test_a_question_after_a_dismissed_dialog_is_listed(self):
        ask = {"type": "tool_use", "id": "t1", "name": "AskUserQuestion", "input": {"questions": [{"question": "Drop the old table?"}]}}
        dialog = self.row("", kind="assistant", timestamp="2026-06-02T10:01:00.000Z", message={"content": [ask]})
        for stamp, shown in (("2026-06-02T10:02:00.000Z", True), ("2026-06-02T10:01:00.000Z", False), ("2026-06-02T10:00:30.000Z", False)):
            with self.subTest(stamp):
                said = self.row("Delete the backups?", kind="assistant", timestamp=stamp)
                self.log("a", self.row("migrate it", timestamp="2026-06-02T10:00:00.000Z"), said, dialog)
                out = self.recall("--limit", "0")[1]
                self.assertIn("ASKED, NOT ANSWERED: Drop the old table?", out)
                self.assertEqual("may be asking: Delete the backups?" in out, shown)

    def test_a_note_on_a_dialog_answer_is_shown(self):
        for note, shown in (("but migrate later", "but migrate later"), ("hunter2zz", "[masked]")):
            result = {"answers": {"Which password store?": "SQLite"}, "annotations": {"Which password store?": {"notes": note}}}
            self.log("a", self.row("go"), self.row("", toolUseResult=result))
            self.assertIn(f"ANSWER: Which password store? → SQLite ({shown})\n", self.recall()[1])

    def test_the_header_says_when_the_window_starts(self):
        now = r.datetime(2026, 6, 3, 10, 30, tzinfo=r.timezone.utc)
        with mock.patch.object(r, "datetime", mock.Mock(wraps=r.datetime, now=lambda _: now)):
            self.assertIn(", since 2026-06-02 10:30 (times are UTC)", self.recall("--since", "1d")[1])
        self.assertIn(", since 2026-06-01 (times are UTC)", self.recall()[1])

    def test_a_bad_window_names_every_form(self):
        with contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
            r.main(["--since", "2w"])
        self.assertIn("use Nd or YYYY-MM-DD, not '2w' (or all)", err.getvalue())

    def test_says_how_far_back_the_logs_reach(self):
        self.assertIn("NO CLAUDE LOGS FOUND", self.recall()[1])
        self.log("a", self.row("hello there"))
        out = self.recall("--since", "all")[1]
        # Codex keeps its own logs, which can go back further.
        self.assertRegex(out, r"OLDEST CLAUDE LOG last used [\d-]+: any session last used before that is only in")
        self.assertNotIn("NO CLAUDE LOGS", out)
        self.log("old", self.row("written long ago"))
        os.utime(self.tmp / "claude/projects/p/old.jsonl", (1_700_000_000, 1_700_000_000))
        out = self.recall()[1]
        self.assertNotIn("OLDEST CLAUDE LOG", out)
        self.assertNotIn("written long ago", out)

    def test_a_damaged_log_never_stops_the_digest(self):
        self.log("bad", '{"type":"user","cwd":"/cut/o', self.row("not ours", cwd=self.other))
        first_key = {"cwd": str(self.repo), **self.row("asked after a cut line")}
        self.log("cut", '{"type":"user","cwd":"/cut/o', first_key, r'{"cwd":"/bad\x"}')
        self.log("a", self.row("asked here"), self.row(f"half an emoji {chr(0xD83D)}", kind="assistant"))
        code, out = self.recall()
        self.assertEqual(code, 0)
        self.assertIn("asked here", out)
        self.assertIn("asked after a cut line", out)
        out.encode()

    def test_only_the_headless_rows_of_a_mixed_session_are_dropped(self):
        for source in ("sdk-cli", "sdk-py", "sdk-ts"):
            with self.subTest(source):
                self.log("a", self.row("design it together", entrypoint="cli"), self.row("a headless follow-up", kind="assistant", entrypoint=source, cwd=self.tmp / "gone"))
                _, out = self.recall()
                self.assertNotIn("gone folders", out)
                self.assertIn("design it together", out)
                self.assertNotIn("headless", out)

    def test_messages_typed_while_the_agent_worked(self):
        def queued(text, stamp, kind="human"):
            note = {"type": "queued_command", "commandMode": "prompt", "prompt": text, "origin": {"kind": kind}}
            return self.row("", kind="attachment", attachment=note, timestamp=stamp)

        self.log(
            "a",
            self.row("push it"),
            self.row("done", kind="assistant", timestamp="2026-06-02T13:00:00.000Z"),
            queued("do NOT push anything", "2026-06-02T11:00:00.000Z"),
            queued("push it", "2026-06-02T11:00:00.000Z"),
            queued("go on", "2026-06-02T11:00:00.000Z"),
            queued("go on", "2026-06-02T12:00:00.000Z"),
            queued("typed twice", "2026-06-02T12:00:00.000Z"),
            queued("from another agent", "2026-06-02T11:00:00.000Z", "peer"),
            # One of the two is logged again when it is delivered.
            self.row("go on", timestamp="2026-06-02T12:30:00.000Z", promptSource="queued"),
            self.row("typed twice", timestamp="2026-06-02T14:00:00.000Z", promptSource="typed"),
        )
        _, out = self.recall("--session", "a")
        self.assertLess(out.index("do NOT push anything"), out.index("agent: done"))
        # The same words sent earlier are another message.
        self.assertIn("06-02T10:00 USER: push it", out)
        self.assertIn("06-02T11:00 USER: push it", out)
        self.assertEqual(out.count("go on"), 2)
        self.assertEqual(out.count("typed twice"), 2)
        self.assertNotIn("another agent", out)

    def dialog(self, name, *after, result=None):
        ask = {"type": "tool_use", "id": "t1", "name": "AskUserQuestion", "input": {"questions": [{"question": "Drop the old table?"}]}}
        rows = [self.row("migrate it"), self.row("", kind="assistant", message={"content": [{"type": "text", "text": "Two options."}, ask]})]
        if result:
            rows.append(self.row("", message={"content": [{"type": "tool_result", "tool_use_id": "t1", **result}]}))
        self.log(name, *rows, *after)

    def test_unanswered_question_dialogs(self):
        said = "The user doesn't want to proceed. To tell you how to proceed, the user said:\nkeep it for now\n\nNote: more"
        for name, result, shown in [
            ("open", None, "ASKED, NOT ANSWERED: Drop the old table?"),
            ("dismissed", {"is_error": True, "content": "The user doesn't want to proceed."}, "ASKED, NOT ANSWERED: Drop the old table?"),
            ("feedback", {"is_error": True, "content": said}, "ANSWER: Drop the old table? → keep it for now\n"),
            ("chat", {"is_error": True, "content": said.replace("keep it for now", "The user wants to clarify these questions.\n(No answer provided)")}, OPEN),
            ("notice", {"is_error": True, "content": said.replace("keep it for now", "[From the app, not the user: a chat message is waiting]")}, OPEN),
            ("invalid", {"is_error": True, "content": "<tool_use_error>bad input"}, None),
            ("answered", {"content": 'Your questions have been answered: "Drop the old table?"="No"'}, None),
        ]:
            for args in ((), ("--session", name)):
                with self.subTest(name=name, args=args):
                    self.dialog(name, result=result)
                    block = next(b for b in self.recall(*args)[1].split("### ") if b.startswith(f"{name} "))
                    self.assertNotIn("rejected", block)
                    if shown:
                        self.assertIn(shown, block)
                        self.assertEqual("ANSWER: Drop" in block, name == "feedback")
                    else:
                        self.assertNotIn("Drop the old table?", block)
        # What the user sent next settles it for the digest, unless it only steers the tool.
        steering = (*map(app, ("/effort high", "/clear", "/diff", "/a-new-one", "/fork", "/goal clear")), *map(skill, ("/recall it", "/me:recall", "/doctor")))
        work = (app("/fork drop it"), app("/goal drop it"), skill("/ship-spec drop it"), skill("/recall-notes"), "/doctor/{id} returns 500", "/recall.py crashes")
        for text, settled in [("leave the table alone", True), *((w, True) for w in work), *((s, False) for s in steering)]:
            with self.subTest(text):
                self.dialog("open", self.row(text))
                block = self.recall()[1].split("### open ")[1].split("###")[0]
                self.assertEqual("NOT ANSWERED" not in block, settled)
                self.assertNotIn("answered in", block)

    def test_every_way_to_reply_settles_a_question(self):
        paste = '<pasted_content id="0f74">\npasted words\n</pasted_content id="0f74">'
        image = {"type": "image", "source": {}}
        note = {"type": "queued_command", "commandMode": "prompt", "prompt": [image], "origin": {"kind": "human"}}
        for name, row, shown in [
            ("paste", self.row(paste), "USER: [attachment]"),
            ("paste and words", self.row(f"{paste} use this"), "USER: use this"),
            ("image", self.row("", message={"content": [image]}), "USER: [attachment]"),
            ("queued image", self.row("", kind="attachment", attachment=note), "USER: [attachment]"),
            ("queued preview", self.row("", kind="attachment", attachment={**note, "prompt": "<preview-annotation-context>noise</preview-annotation-context>\nkeep it"}), "USER: keep it"),
            ("queued recall", self.row("", kind="attachment", attachment={**note, "prompt": "/recall noise"}), None),
            ("arrow", self.row("<- that one"), "USER: <- that one"),
            ("whole element", self.row("<user-card>a</user-card>"), "USER: <user-card>a</user-card>"),
            ("element first", self.row("<my-element></my-element> does not render"), "USER: <my-element></my-element> does not render"),
            ("element", self.row("<my-button> does not render"), "USER: <my-button> does not render"),
            ("preview", self.row("<preview-annotation-context>noise</preview-annotation-context>\nyes, drop it"), "USER: yes, drop it"),
            ("editor", self.row("<ide_selection>noise</ide_selection>\nkeep it", entrypoint="claude-vscode", promptSource="sdk"), "USER: keep it"),
            ("quoted command", self.row("no, <command-name>/clear</command-name> ran"), "USER: no, <command-name>/clear</command-name> ran"),
            ("shell", self.row("<bash-input>noise</bash-input>\n<bash-stdout>noise</bash-stdout><bash-stderr></bash-stderr>"), None),
            ("artifact", self.row("<artifact-content-authored-by-others>noise"), None),
            ("reminder", self.row("<system-reminder>noise</system-reminder>"), None),
            ("shell output", self.row("<bash-stdout>noise</bash-stdout>"), None),
            ("interrupted", self.row("[Request interrupted by user]"), None),
            # What other agents and tasks send is not the user's.
            ("agent", self.row("noise", promptSource="system", origin={"kind": "peer"}), None),
        ]:
            with self.subTest(name):
                self.dialog("a", row)
                _, out = self.recall()
                self.assertEqual(OPEN in out, shown is None)
                self.assertIn(shown or "", out)
                for hidden in ("noise", "pasted", "interrupted"):
                    self.assertNotIn(hidden, out)

    def test_a_reply_typed_in_another_folder_settles_a_question(self):
        queued = {"type": "queued_command", "commandMode": "prompt", "origin": {"kind": "human"}}
        for name, row, settled in [
            ("message", self.row("leave it", cwd=self.other), True),
            ("dialog", self.row("", cwd=self.other, toolUseResult={"answers": {"Which?": "leave it"}}), True),
            ("queued", self.row("", kind="attachment", cwd=self.other, attachment={**queued, "prompt": "leave it"}), True),
            ("steering", self.row(app("/effort high"), cwd=self.other), False),
            ("agent", self.row("leave it", kind="assistant", cwd=self.other), False),
            ("subagent", self.row("leave it", cwd=self.other, isSidechain=True), False),
        ]:
            with self.subTest(name):
                self.dialog("a", row)
                for args in ((), ("--session", "a")):
                    self.assertNotIn("leave it", self.recall(*args)[1])
                self.assertEqual(OPEN not in self.recall()[1], settled)

    def test_an_old_question_in_a_folder_that_may_be_ours_is_named(self):
        early = {"timestamp": "2026-05-01T10:00:00.000Z", "cwd": str(self.tmp / "gone")}
        links = [{"type": "pr-link", "prNumber": 1, "prRepository": repo, **early} for repo in ("me/app", "x/y")]
        asked = self.row("", kind="assistant", message={"content": [ASK]}, **early)
        folder = f"{self.tmp}/gone (1 session, e.g. a)"
        for name, rows, shown in [
            ("open", [asked, *links], folder),
            ("unlinked", [asked], "1 other gone folder"),
            ("answered", [asked, self.row("leave it", **early), *links], None),
            ("picked", [asked, self.row("", message={"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "No"}]}, **early), *links], None),
            ("only talk", [self.row("AskUserQuestion", **early), *links], None),
        ]:
            with self.subTest(name):
                self.log("a", *rows)
                self.age("a")
                _, out = self.recall()
                self.assertIn(shown or "", out)
                self.assertEqual("gone folder" in out.lower(), shown is not None)

    def test_open_questions_of_sessions_shown_by_title_only(self):
        self.dialog("asking")
        self.log("newer", self.row("fix the docs", timestamp="2026-06-03T10:00:00.000Z"))
        rest = self.recall("--limit", "1")[1].split("open questions only")[1]
        self.assertIn("- asking 2026-06-02 migrate it\n  - 06-02T10:00 ASKED, NOT ANSWERED: Drop the old table?\n", rest)

    def test_the_words_around_the_last_question_are_shown(self):
        long = "\n".join(f"{n}. Option {n}: " + "rewrite the exporter " * 8 for n in range(1, 8))
        for text, shown in [
            ("Shall I merge PR no. 5, e.g. today?", "Shall I merge PR no. 5, e.g. today?"),
            ("Shall I drop `a?`?", "Shall I drop `a?`?"),
            (f"Looked at it.\n\nWhich one should I take?\n\n{long}", "Looked at it. Which one should I take? 1. Option 1"),
            ("Which one?\n\nOptions:\n**Option A:** x\n**Option B:** y", "Which one? Options: **Option A:** x **Option B:** y"),
            ("Two things:\n1. Drop the table?\n2. Keep the flag?", "Two things: 1. Drop the table? 2. Keep the flag?"),
            ('Should it say "Save?"', 'Should it say "Save?"'),
            ("Really delete it?!", "Really delete it?!"),
            ("Apply this?\n```\ngrep 'a? b' f\n```", "Apply this? ``` grep"),
            ("```npm test``` passes. Should I push?", "```npm test``` passes. Should I push?"),
            ("Fences open with ``` in markdown. Want me to fix them?", "Fences open with ``` in markdown. Want me to fix them?"),
            ("Want me to check whether the token is fakevalue1?", "Want me to check whether the token [masked]?"),
            ("Want me to check whether the token is expired?", "Want me to check whether the token is expired?"),
            # With its answer, so the reader can tell.
            ("Did it break anything? No, all tests pass.", "Did it break anything? No, all tests pass."),
            ("I ran `grep -c 'a? b' f`. All good.", None),
            ("I ran this:\n\n```\ngrep 'a? b' f\n```\n\nAll checks pass.", None),
            ("It uses user?.name now, see https://x.y/?a=1. All done.", None),
        ]:
            with self.subTest(text[:40]):
                self.log("a", self.row("migrate it"), self.row(text, kind="assistant"))
                out = self.recall("--limit", "0")[1]
                self.assertEqual("agent may be asking: " + (shown or "") in out, shown is not None)
                # Not said twice when the last words have it.
                self.assertEqual("agent may be asking: " + (shown or "") in self.recall()[1], "Option 7" in text)
        self.log("a", self.row("migrate it"), self.row(f"Why now? {'So. ' * 200}Merge it?", kind="assistant"))
        self.assertRegex(self.recall("--limit", "0")[1], r"may be asking: ….*So\. Merge it\?\n")
        self.log("a", self.row("migrate it"), self.row(f"Merge it? {'So. ' * 900}", kind="assistant"))
        self.assertLess(len(re.search("may be asking: (.*)", self.recall("--limit", "0")[1])[1]), 500)
        # Masked before it is cut: the end of a quoted secret alone would not be recognised.
        self.log("a", self.row("migrate it"), self.row(f'password="{"blue horse " * 30}" Keep it?', kind="assistant"))
        self.assertNotIn("horse", self.recall("--limit", "0")[1])

    def test_long_messages_are_searched_fast(self):
        start = time.perf_counter()
        for text in ("a " * 100_000, "a?b" * 60_000, "a? " * 60_000, "- a?\n" * 40_000, "`" * 100_001):
            r.may_ask(r.Session("a", last=(STAMP, "agent", text, None)))
        self.assertLess(time.perf_counter() - start, 5)

    def test_last_words_answered_elsewhere_say_so(self):
        label = "agent's last words (the session went on elsewhere): Merge it?"
        ask = self.row("Merge it?", kind="assistant")
        for name, rows, shown in [
            ("elsewhere", [ask, self.row("yes, merge it", cwd=self.other)], True),
            ("here", [ask, self.row("yes, merge it")], False),
            ("short", [ask, self.row("yes")], False),
            ("open", [ask, self.row(app("/exit"))], False),
        ]:
            with self.subTest(name):
                self.log("a", self.row("start"), self.row("Looked.", kind="assistant"), self.row("tidy up"), *rows)
                self.assertIn("agent: Looked.", self.recall("--session", "a")[1])
                out = self.recall()[1]
                self.assertEqual(label in out, shown)
                self.assertIn("Merge it?", out)
                self.assertEqual("agent (the session went on elsewhere): Merge it?" in self.recall("--session", "a")[1], shown)
        self.log("a", self.row("tidy up"), ask)
        self.age("a", 1_800_000_000)
        self.log("fork", ask, self.row("yes, merge it"))
        self.age("fork", 1_800_000_001)
        self.assertIn(label, self.recall()[1])

    def test_plain_questions_of_sessions_shown_by_title_only(self):
        options = "1. Drop it. 2. Keep it behind a flag, " + "for now " * 40
        ask = self.row(f"Looked at a.py. Which one, a.py or b.py? {options}", kind="assistant")
        line = "agent may be asking: Looked at a.py. Which one, a.py or b.py? 1. Drop it."
        copy = {"timestamp": "2026-06-02T12:00:00.000Z"}
        for name, rows, fork, shown in [
            ("open", [ask], [], True),
            ("steering", [ask, self.row(app("/exit"))], [], True),
            ("app notice", [ask, self.row("Session limit reached", kind="assistant", message={"model": "<synthetic>", "content": [{"type": "text", "text": "Session limit reached"}]})], [], True),
            ("answered", [ask, self.row("2")], [], False),
            ("elsewhere", [ask, self.row("2", cwd=self.other)], [], False),
            ("no question", [self.row("Done, see https://x.y/?a=1", kind="assistant")], [], False),
            ("answered in a fork", [ask], [ask, self.row("2", **copy)], False),
            ("open in a fork", [ask], [ask, self.row(app("/exit"), **copy)], True),
        ]:
            with self.subTest(name):
                self.log("asking", self.row("migrate it"), *rows)
                self.age("asking", 1_800_000_000)
                self.log("fork", *fork)
                self.age("fork", 1_800_000_001)
                out = self.recall("--limit", "0")[1]
                self.assertEqual(line in out, shown)
                self.assertEqual("may be asking" in out, shown)
                self.log("fork")
                # This session can be the fork. It is not shown, but its reply counts.
                self.log("current", *fork)
                self.assertEqual(line in self.recall("--limit", "0")[1], shown)
                self.log("current")
        self.log("asking", self.row("migrate it"), self.row("", kind="assistant", message={"content": [{"type": "text", "text": "Which one?"}, ASK]}))
        out = self.recall("--limit", "0")[1]
        self.assertIn(OPEN, out)
        self.assertNotIn("may be asking", out)
        self.log("asking")
        self.codex("cdx", self.repo, self.event("user_message", message="migrate it"), self.event("agent_message", message="Drop it?"))
        self.assertIn("- cdx 2026-06-02 migrate it\n  - 06-02T10:00 agent may be asking: Drop it?", self.recall("--limit", "0")[1])
        said = [self.event("agent_message", message="Drop it?"), self.event("user_message", message="leave it")]
        self.codex("cdx", self.repo, *said)
        self.assertNotIn("may be asking", self.recall("--limit", "0")[1])
        # Answered from another folder.
        self.codex("cdx", self.repo, said[0], {"type": "turn_context", "timestamp": STAMP, "payload": {"cwd": str(self.other)}}, said[1])
        self.assertNotIn("may be asking", self.recall("--limit", "0")[1])
        self.assertIn("last words (the session went on elsewhere): Drop it?", self.recall()[1])
        self.assertNotIn("leave it", self.recall()[1])
        self.codex("cdx", self.repo)

    def age(self, name, stamp=1_700_000_000):
        os.utime(self.tmp / f"claude/projects/p/{name}.jsonl", (stamp, stamp))

    def test_questions_from_before_the_window_are_still_open(self):
        early = {"timestamp": "2026-05-01T10:00:00.000Z"}
        ask = {"type": "tool_use", "id": "t1", "name": "AskUserQuestion", "input": {"questions": [{"question": "Drop the\nold table?"}]}}
        asked = [self.row("migrate it", gitBranch="early", **early), self.row("", kind="assistant", message={"content": [ask]}, **early)]
        link = {"type": "pr-link", "prNumber": 9, "prRepository": "me/app", **early}
        self.log("old", *asked, link)
        self.log("quiet", self.row("an old message", **early))
        self.log("replied", *({**x, "uuid": f"r{i}"} for i, x in enumerate(asked)), self.row("leave it", **early))
        for name in ("old", "quiet", "replied"):
            self.age(name)
        self.log("both", *({**x, "uuid": f"b{i}"} for i, x in enumerate(asked)), self.row("done", kind="assistant"))
        self.fake_gh([self.pr(9)])
        _, out = self.recall(live=True)
        self.assertIn(": 1 session\n", out)
        both, old = out.split("## 1 session from before the window")
        line = "- 05-01T10:00 ASKED, NOT ANSWERED: Drop the old table?\n"
        self.assertIn(line, both)
        self.assertNotIn("migrate it", both)
        self.assertNotIn("branches: early", both)
        self.assertIn(f"- old 2026-05-01 migrate it #9\n  {line}", old)
        self.assertIn("- #9 merged", old)
        self.assertEqual(out.count("NOT ANSWERED"), 2)
        for hidden in ("an old message", "leave it"):
            self.assertNotIn(hidden, out)
        # The topic finds them by their question, or by what the old session was about.
        for topic, count in (("drop the old", 2), ("early", 1), ("nothing", 0)):
            with self.subTest(topic):
                self.assertEqual(self.recall("--topic", topic)[1].count("NOT ANSWERED"), count)
        # Opening one shows it whole.
        self.assertIn("migrate it", self.recall("--session", "old")[1])
        self.assertEqual(self.recall("--session", "both")[1].count("NOT ANSWERED"), 1)
        # A question in the window is one message, not two.
        self.dialog("now")
        self.assertIn("topic: 0 titles/branches/files/PRs, 1 message", self.recall("--topic", "drop the old")[1].split("### now")[1])
        self.assertEqual(self.recall("--session", "now")[1].count("NOT ANSWERED"), 1)
        # Rows shared with another log only matter in the window.
        self.log("fork", *asked, self.row("leave it"))
        self.assertNotIn("shares log rows", self.recall()[1])
        # Answered there, so the old session has nothing left to show.
        self.assertNotIn("before the window", self.recall()[1])

    def test_an_old_log_is_not_searched_for_gone_folders(self):
        self.dialog("a")
        self.log("old", self.row("AskUserQuestion", cwd=self.tmp / "gone"))
        self.age("old")
        self.assertNotIn("gone folders", self.recall()[1])

    def test_a_question_answered_in_a_fork_is_settled(self):
        ask = {"type": "tool_use", "id": "t1", "name": "AskUserQuestion", "input": {"questions": [{"question": "Drop the old table?"}]}}
        asked = [self.row("migrate it"), self.row("", kind="assistant", message={"content": [ask]})]
        said = {"type": "tool_result", "tool_use_id": "t1", "is_error": True, "content": "To proceed, the user said:\nkeep it"}
        self.log("orig", *asked)
        self.age("orig", 1_800_000_000)
        for name, after, settled in [
            ("typed", [self.row("leave it")], True),
            ("dialog", [self.row("", toolUseResult={"answers": {"Drop the old table?": "No"}})], True),
            ("feedback", [self.row("", message={"content": [said]})], True),
            ("result", [self.row("", message={"content": [{**said, "is_error": False}]}, toolUseResult={"answers": {"Drop the old table?": "No"}})], True),
            ("unanswered", [self.row(app("/clear")), self.row("bye", kind="assistant")], False),
        ]:
            with self.subTest(name):
                self.log("fork", *asked, *after)
                self.age("fork", 1_800_000_100)
                _, out = self.recall()
                self.assertEqual("NOT ANSWERED" not in out, settled)
                self.assertEqual("a question left open here was answered in fork" in out, settled)
                # Opened by id, the first session is read with its own copy of the question.
                out = self.recall("--session", "orig")[1]
                self.assertEqual("was answered in fork" in out, settled)
                self.assertIn(f"ASKED{' (answered elsewhere)' if settled else ', NOT ANSWERED'}: Drop the old table?", out)
        self.log("fork", *asked)
        self.age("fork", 1_800_000_100)
        self.assertIn(": 1 session\n", self.recall()[1])
        # The session /recall runs in can be the fork. Asking for a brief answers nothing.
        for text, settled in (("leave it", True), (skill("/recall the table"), False)):
            with self.subTest(text):
                self.log("current", *asked, self.row(text))
                _, out = self.recall()
                self.assertEqual(OPEN not in out, settled)
                self.assertIn(": 1 session\n", out)
                self.assertNotIn("leave it", out)
        (self.tmp / "claude/projects/p/current.jsonl").unlink()
        (self.tmp / "claude/projects/p/current.jsonl").mkdir()
        self.assertIn("1 log could not be read", self.recall()[1])

    def test_opening_an_unreadable_session_says_so(self):
        self.log("a", self.row("hello there"))
        (self.tmp / "claude/projects/p/abc.jsonl").symlink_to(self.tmp / "nowhere")
        code, out = self.recall("--session", "abc")
        self.assertEqual(code, 1)
        self.assertIn("1 log could not be read, so NOT checked", out)

    def test_a_short_reply_to_the_last_words_is_shown(self):
        ask = self.row("Shall I push it?", kind="assistant")
        self.log("a", self.row("build the cache"), ask, self.row("no"), self.row(app("/exit")))
        _, out = self.recall()
        self.assertIn("USER (after that): no\n", out)
        self.assertNotIn("/exit", out)

    def test_commands_reminders_and_summaries(self):
        summary = self.row("what came before", isCompactSummary=True)
        self.log("a", summary, self.row(skill("/review PR #5")), self.row("fix it<system-reminder>noise</system-reminder>"))
        _, out = self.recall("--session", "a")
        self.assertIn("SUMMARY: what came before", out)
        self.assertIn("USER: /review PR #5\n", out)
        self.assertIn("USER: fix it\n", out)

    def test_edited_paths_are_relative_to_the_checkout(self):
        def edit(path):
            return {"type": "tool_use", "name": "Edit", "input": {"file_path": str(path)}}

        edits = [edit(self.repo / "src/cache.py"), edit(self.repo / ".git/info/exclude"), edit(self.tmp / "scratch.py")]
        self.log("a", self.row("speed it up", cwd=self.repo / "src"), self.row("", kind="assistant", message={"content": edits}))
        self.assertIn("edited: src/cache.py\n", self.recall()[1])

    def test_a_linked_pr_outside_the_window_is_left_out(self):
        link = {"type": "pr-link", "prNumber": 7, "prRepository": "me/app"}
        self.log("a", self.row("hello there"), {**link, "timestamp": "2026-05-01T10:00:00.000Z"}, {**link, "timestamp": STAMP, "prNumber": 8})
        self.assertIn("PRs: #8\n", self.recall()[1])

    def test_a_fork_knows_the_prs_of_its_upstream(self):
        self.git("remote", "add", "upstream", "github.com:up/app.git")
        link = {"type": "pr-link", "timestamp": STAMP, "prNumber": 7, "prRepository": "up/app"}
        self.log("a", self.row("work in a removed folder", cwd=self.tmp / "gone"), link)
        self.fake_gh([self.pr(7)], repo="up/app")
        _, out = self.recall(live=True)
        self.assertIn("work in a removed folder", out)
        self.assertIn("PRs: #7\n", out)
        self.assertIn("- #7 merged", out)

    def test_bare_repo_with_worktrees_next_to_it(self):
        self.commit("init")
        hub = self.tmp / "hub"
        self.git("clone", "-q", "--bare", str(self.repo), str(hub / ".bare"))
        self.git("worktree", "add", "-q", str(hub / "main"), "main", cwd=hub / ".bare")
        os.chdir(hub / "main")
        self.log("a", self.row("asked in the hub", cwd=hub))
        self.log("b", self.row("asked in a removed worktree", cwd=hub / "old"))
        self.fake_gh()
        _, out = self.recall(live=True)
        self.assertIn("asked in the hub", out)
        self.assertIn("asked in a removed worktree", out)
        self.assertNotIn("git status failed", out)
        with mock.patch.object(Path, "home", return_value=hub):
            self.assertEqual(r.worktrees()[1], [str(hub / ".bare")])
        # What is next to a repo named app.git is not its work.
        projects = self.tmp / "projects"
        self.git("clone", "-q", "--bare", str(self.repo), str(projects / "app.git"))
        self.git("worktree", "add", "-q", str(self.tmp / "tree"), "main", cwd=projects / "app.git")
        (projects / "other").mkdir()
        os.chdir(self.tmp / "tree")
        self.log("c", self.row("asked in a neighbour", cwd=projects / "other"))
        self.assertNotIn("asked in a neighbour", self.recall()[1])

    def test_a_submodule_is_listed_once(self):
        self.commit("init")
        whole = self.tmp / "whole"
        self.git("init", "-q", str(whole))
        self.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", str(self.repo), "sub", cwd=whole)
        os.chdir(whole / "sub")
        self.assertEqual(r.worktrees()[0], [str(whole / "sub")])
        # A worktree whose folder was deleted by hand is still one of the repo's.
        os.chdir(self.repo)
        self.git("worktree", "add", "-q", str(self.tmp / "deleted"), "-b", "deleted")
        shutil.rmtree(self.tmp / "deleted")
        self.assertIn(str(self.tmp / "deleted"), r.worktrees()[0])
        # Nor does one that git can no longer read vanish.
        self.git("worktree", "add", "-q", str(self.tmp / "broken"), "-b", "broken")
        (self.tmp / "broken/.git").write_text("gitdir: /nonexistent")
        self.fake_gh()
        self.assertRegex(self.recall(live=True)[1], r"/broken: git status failed")

    def test_a_failed_worktree_list_is_said(self):
        self.log("a", self.row("hello there"))
        run = r.run
        with mock.patch.object(r, "run", lambda *cmd, **kw: None if "worktree" in cmd else run(*cmd, **kw)):
            out = self.recall()[1]
        self.assertIn("other worktrees NOT checked", out)
        self.assertIn("hello there", out)
        self.assertNotIn("worktrees NOT checked", self.recall()[1])

    def test_bad_flags_are_usage_errors(self):
        for args in (("--since", "99999999d"), ("--limit", "-3"), ("--topic", "(")):
            with self.subTest(args), self.assertRaises(SystemExit) as stop, contextlib.redirect_stderr(io.StringIO()):
                r.main(["--no-live", *args])
            self.assertEqual(stop.exception.code, 2)

    def test_failed_gh_is_never_reported_as_no_prs(self):
        for working in (0, 1):  # calls before gh fails
            replies = iter([[]] * working)
            with self.subTest(working), mock.patch.object(r, "gh", lambda *a, replies=replies: next(replies, None)):
                self.assertIn("gh failed: PR state NOT checked", self.recall(live=True)[1])

    def test_the_folder_decides_which_repo_is_read(self):
        # A git hook sets GIT_DIR.
        self.log("a", self.row("add it"))
        with mock.patch.dict(os.environ, {"GIT_DIR": str(self.other / ".git"), "GIT_WORK_TREE": str(self.other), "GIT_INDEX_FILE": "x", "GH_REPO": "me/other"}):
            self.assertIn("# me/app,", self.recall()[1])
            self.assertEqual(r.run("sh", "-c", "echo $GIT_DIR$GIT_WORK_TREE$GIT_INDEX_FILE$GH_REPO$GIT_CONFIG_GLOBAL"), os.devnull)

    def test_live_prs_are_yours_or_linked(self):
        mine = [
            self.pr(10, "OPEN", reviewDecision="CHANGES_REQUESTED", statusCheckRollup=[{"state": "FAILURE"}]),
            self.pr(9, "OPEN", isDraft=True),
            self.pr(8, updatedAt="2026-06-02T00:00:00Z"),
            self.pr(6, title="csv export"),
            self.pr(5),
        ]
        others = [self.pr(4, "OPEN", author={"login": "bob"}), self.pr(3, "OPEN", author={"login": "eve"})]
        calls = self.fake_gh(mine, others)
        numbers = {4, 5, 2}
        fetched = r.fetch_prs(numbers)
        out = r.live_prs(fetched, numbers, None, "2026-06-01")
        self.assertEqual([line.split(" [")[0] for line in out[:-1]], ["- #10 open", "- #9 draft", "- #8 merged", "- #5 merged", "- #4 open"])
        self.assertIn("mergeable; changes requested; checks: 1 failure", out[0])
        self.assertIn("mergeable; no review decision; checks: 1 success", out[1])
        self.assertIn("by bob", out[4])
        self.assertEqual(out[-1], "- not read, check by hand: #2")
        self.assertIn("#6 merged", r.live_prs(fetched, set(), re.compile("csv"), "2026-06-01")[0])
        self.assertEqual(r.live_prs([], set(), None, "2026-06-01"), ["- none"])
        for state, shown in (("BEHIND", "mergeable but behind;"), ("BLOCKED", "mergeable but blocked;"), ("UNSTABLE", "mergeable;"), ("DIRTY", "mergeable;")):
            self.assertIn(shown, r.pr_line(self.pr(1, "OPEN", mergeStateStatus=state)))
        # The slow fields are only asked for where they are shown.
        self.assertNotIn("mergeable", next(c for c in calls if "all" in c)[-1])

    def test_an_old_open_pr_is_listed_and_the_cut_is_said(self):
        self.fake_gh([*(self.pr(n) for n in range(150, 1, -1)), self.pr(1, "OPEN")])
        out = r.live_prs(r.fetch_prs(), set(), None, "2026-06-01")
        self.assertIn("- #1 open", out[0])
        self.assertIn("only your 100 newest PRs", out[-1])
        with mock.patch.object(r, "PR_LIMIT", 2):
            mine = [{k: v for k, v in self.pr(n).items() if k != "author"} for n in (1, 2)]
            self.assertIn("only your 2 newest PRs", r.live_prs(mine, set(), None, "2026-06-01")[-1])
            self.assertEqual(r.live_prs([mine[0], self.pr(3)], set(), None, "2026-06-01"), ["- none"])

    def test_live_state_names_unsaved_work_and_a_merged_pr(self):
        (self.repo / "blåbær.txt").write_text("x")
        prs = [self.pr(7, branch="main")]
        del prs[0]["author"]
        line = f"- {self.repo} [main]: 1 uncommitted (blåbær.txt), 0 commits on no remote"
        self.assertEqual(r.live_worktrees([str(self.repo)], prs), [f"{line}; PR #7 merged"])
        prs[0].update(state="OPEN", isDraft=True)
        self.assertEqual(r.live_worktrees([str(self.repo)], prs), [f"{line}; PR #7 draft"])
        prs[0].update(state="CLOSED")
        self.assertEqual(r.live_worktrees([str(self.repo)], prs), [f"{line}; PR #7 closed"])
        # Someone else's PR from a branch with the same name.
        self.assertEqual(r.live_worktrees([str(self.repo)], [self.pr(7, branch="main")]), [line])

    def test_a_failed_git_status_is_said(self):
        self.assertIn("git status failed", r.live_worktrees([str(self.tmp)], [])[0])

    def test_unpushed_work_on_any_branch(self):
        self.commit("init")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        trees = [str(self.repo)]
        self.assertEqual(r.live_worktrees(trees, []), ["- every worktree and branch is clean and pushed"])
        self.git("switch", "-q", "-c", "forgotten")
        first = self.commit("one")
        self.commit("two")
        out = r.live_worktrees(trees, [])
        self.assertIn("[forgotten]: 0 uncommitted, 2 commits on no remote", out[0])
        self.assertEqual(len(out), 1)
        self.git("switch", "-q", "main")
        self.assertIn("- branch forgotten, not checked out: 2 commits on no remote", r.live_worktrees(trees, [])[0])
        # Its PR was merged and its remote branch deleted: only what the PR never had is unpushed.
        clean = ["- every worktree and branch is clean and pushed"]
        tip = self.git("rev-parse", "forgotten")
        # Rebased since: the PR still lists the commit, but its last one is not in this branch.
        self.fake_gh([self.pr(7, branch="forgotten", commits=[{"oid": first}])])
        self.assertIn("1 commit on no remote", r.live_worktrees(trees, [])[0])
        # An older PR than those already read, behind a newer one from the same branch name.
        self.fake_gh([self.pr(9, "CLOSED", branch="forgotten"), self.pr(7, branch="forgotten", headRefOid=tip)])
        self.assertEqual(r.live_worktrees(trees, []), clean)
        with mock.patch.object(r, "LOOKUP_LIMIT", 0):
            out = r.live_worktrees(trees, [])
        unsure = "2 commits on no remote (they may be in a PR: NOT checked on GitHub)"
        self.assertIn(unsure, out[0])
        # With one lookup allowed and one needed, nothing was skipped.
        self.fake_gh()
        with mock.patch.object(r, "LOOKUP_LIMIT", 1):
            self.assertNotIn("NOT checked", "".join(r.live_worktrees(trees, [])))
        # After gh failed once, it is not asked again for every branch.
        calls = self.fake_gh()
        self.assertIn(unsure, r.live_worktrees(trees, None)[0])
        self.assertEqual(calls, [])
        self.git("branch", "second", "forgotten")
        with mock.patch.object(r, "gh", side_effect=[None]) as gh:
            out = r.live_worktrees(trees, [])
        self.assertEqual(["NOT checked on GitHub" in line for line in out], [True, True])
        self.assertEqual(gh.call_count, 1)
        with mock.patch.object(r, "LOOKUP_LIMIT", 1):
            self.assertEqual(["NOT checked on GitHub" in line for line in r.live_worktrees(trees, [])], [False, True])
        self.git("branch", "-D", "second")
        # Someone else's PR, checked out under another name, needs no lookup. Work on top of it is still unpushed.
        self.fake_gh()
        self.assertEqual(r.live_worktrees(trees, [self.pr(8, branch="theirs", headRefOid=tip)]), clean)
        self.assertIn("1 commit on no remote", r.live_worktrees(trees, [self.pr(8, branch="theirs", headRefOid=first)])[0])

    def test_a_pr_checked_out_without_its_branch_name_is_not_unpushed(self):
        self.commit("init")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("switch", "-q", "--detach")
        first, tip = self.commit("one"), self.commit("two")
        trees, clean = [str(self.repo)], ["- every worktree and branch is clean and pushed"]
        self.assertIn("[detached]: 0 uncommitted, 2 commits on no remote (they may be in a PR: NOT checked", r.live_worktrees(trees, None)[0])
        theirs = self.pr(8, "OPEN", branch="theirs", headRefOid=tip, commits=[{"oid": first}, {"oid": tip}])
        self.fake_gh(others=[theirs])
        self.assertEqual(r.live_worktrees(trees, []), clean)
        self.git("switch", "-q", "-c", "review-8")
        self.assertEqual(r.live_worktrees(trees, []), clean)
        # Work on top of it is still unpushed.
        self.commit("three")
        self.assertTrue(r.live_worktrees(trees, [])[0].endswith("[review-8]: 0 uncommitted, 1 commit on no remote"))

    def test_commits_of_two_prs_are_both_left_out(self):
        self.commit("init")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("switch", "-q", "-c", "side")
        side = self.commit("side")
        self.git("switch", "-q", "-c", "feature", "main")
        old = self.commit("old")
        self.git("merge", "-q", "--no-ff", "-m", "merge", "side")
        self.git("branch", "-D", "side")
        self.fake_gh(others=[self.pr(5, branch="feature", headRefOid=old)])
        out = r.live_worktrees([str(self.repo)], [self.pr(6, branch="side", headRefOid=side)])
        self.assertIn("[feature]: 0 uncommitted, 1 commit on no remote", out[0])

    def test_a_branch_in_a_rebase_is_listed_once(self):
        self.commit("init")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("switch", "-q", "-c", "feat")
        for name in ("one", "two"):
            self.commit(name)
        for backend, args in (("merge", ("--keep-empty", "-x", "false")), ("apply", ("--apply",))):
            with self.subTest(backend):
                if backend == "apply":  # stops on a conflict
                    for branch, text in (("main", "a"), ("feat", "b")):
                        self.git("switch", "-q", branch)
                        (self.repo / "f").write_text(text)
                        self.git("add", "f")
                        self.commit("f")
                    self.git("update-ref", "refs/remotes/origin/main", "main")
                subprocess.run(["git", "rebase", "-q", *args, "main"], cwd=self.repo, capture_output=True, check=False)
                out = r.live_worktrees([str(self.repo)], [])
                self.assertEqual(len(out), 1)
                self.assertIn("[feat, rebase in progress]:", out[0])
                self.assertIn(f"{3 if backend == 'apply' else 2} commits on no remote", out[0])
                self.git("rebase", "--abort")
        self.git("switch", "-q", "--detach")
        subprocess.run(["git", "rebase", "-q", "--force-rebase", "-x", "false", "HEAD~1"], cwd=self.repo, capture_output=True, check=False)
        self.assertIn(" [detached]:", r.live_worktrees([str(self.repo)], [])[0])
        self.git("rebase", "--abort")
        self.git("switch", "-q", "feat")
        # Nothing is unpushed, but it is not finished either.
        self.git("update-ref", "refs/remotes/origin/feat", "feat")
        subprocess.run(["git", "rebase", "-q", "--force-rebase", "-x", "false", "HEAD~1"], cwd=self.repo, capture_output=True, check=False)
        self.assertIn("[feat, rebase in progress]: 0 uncommitted, 0 commits", r.live_worktrees([str(self.repo)], [])[0])

    def test_untracked_files_count_whatever_the_git_config_says(self):
        self.git("config", "status.showUntrackedFiles", "no")
        (self.repo / "new.txt").write_text("x")
        self.assertIn("1 uncommitted (new.txt)", r.live_worktrees([str(self.repo)], [])[0])

    def test_a_worktree_inside_the_checkout_is_not_its_work(self):
        self.commit("init")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("worktree", "add", "-q", "--detach", "wt/side")
        trees = [str(self.repo), str(self.repo / "wt/side")]
        self.assertEqual(r.live_worktrees(trees, []), ["- every worktree and branch is clean and pushed"])
        (self.repo / "wt/note.txt").write_text("x")
        self.assertIn("[main]: 1 uncommitted (wt/)", r.live_worktrees(trees, [])[0])
        # Its name is not a pattern: wt/ab is work of the main checkout.
        (self.repo / "wt/note.txt").unlink()
        self.git("worktree", "add", "-q", "--detach", "wt/a[b]")
        trees.append(str(self.repo / "wt/a[b]"))
        self.assertEqual(r.live_worktrees(trees, []), ["- every worktree and branch is clean and pushed"])
        (self.repo / "wt/ab").write_text("x")
        self.assertIn("[main]: 1 uncommitted (wt/)", r.live_worktrees(trees, [])[0])

    def test_a_failed_git_check_is_never_clean(self):
        self.commit("init")
        self.git("branch", "loose")
        run = r.run
        for command, lines in [("rev-list", ["[main]: 0 uncommitted, unpushed commits NOT checked", "branch loose, not checked out: unpushed commits NOT checked"]),
                               ("for-each-ref", ["branches without a worktree: unpushed commits NOT checked"])]:  # fmt: skip
            with self.subTest(command), mock.patch.object(r, "run", lambda *cmd, command=command, **kw: None if command in cmd else run(*cmd, **kw)):
                out = "\n".join(r.live_worktrees([str(self.repo)], []))
                for line in lines:
                    self.assertIn(line, out)

    def test_other_worktrees_are_not_written_to(self):
        (self.repo / "a.txt").write_text("x")
        self.git("add", "a.txt")
        self.commit("init")
        os.utime(self.repo / "a.txt", (1_700_000_000, 1_700_000_000))
        index = (self.repo / ".git/index").read_bytes()
        r.live_worktrees([str(self.repo)], [])
        self.assertEqual((self.repo / ".git/index").read_bytes(), index)

    def test_names_in_the_live_state_are_masked(self):
        token = "ghp_" + "a1B2" * 9
        self.commit("init")
        (self.repo / f"{token}.txt").write_text("x")
        self.git("switch", "-q", "-c", f"on/{token}")
        self.git("branch", f"off/{token}")
        tree = self.tmp / token
        self.git("worktree", "add", "-q", "-b", "other", str(tree))
        (tree / "new.txt").write_text("x")
        self.fake_gh([self.pr(7, "OPEN", branch=f"pr/{token}", title=f"rotate {token}")])
        self.log("a", self.row("hello there", gitBranch=f"was/{token}"))
        _, out = self.recall(live=True)
        self.assertNotIn("a1B2", out)
        self.assertGreaterEqual(out.count("[masked]"), 7)

    def test_many_unpushed_branches_are_cut(self):
        self.commit("init")
        for i in range(r.BRANCH_LIMIT + 2):
            self.git("branch", f"b{i}")
        out = r.live_worktrees([str(self.repo)], [])
        self.assertEqual(sum("not checked out" in line for line in out), r.BRANCH_LIMIT)
        self.assertIn("older branches", out[-1])

    def test_linked_prs_of_every_session_are_read(self):
        for n, repo in ((41, "me/app"), (42, "me/app"), (43, "x/y")):
            links = ({"type": "pr-link", "timestamp": STAMP, "prNumber": number, "prRepository": repo} for number in (n, None))
            self.log(f"s{n}", self.row(f"review {n}"), *links)
        self.fake_gh(others=[self.pr(n, "OPEN", author={"login": "bob"}) for n in (41, 42, 43)])
        live = self.recall("--limit", "1", live=True)[1].split("## Live now: PRs")[1]
        self.assertIn("- #41 open", live)
        self.assertIn("- #42 open", live)
        self.assertNotIn("- #43", live)  # another repo's PR with that number
        self.assertIn("- not read, check by hand: x/y#43\n", live)
        with mock.patch.object(r, "LINKED_LIMIT", 1):
            self.assertIn("- not read, check by hand: #41", self.recall(live=True)[1])

    def test_the_newest_pr_names_a_branch_used_twice(self):
        prs = [{k: v for k, v in self.pr(n, state, branch="main").items() if k != "author"} for n, state in ((9, "OPEN"), (7, "MERGED"))]
        (self.repo / "new.txt").write_text("x")
        self.assertIn("PR #9 open", r.live_worktrees([str(self.repo)], prs)[0])

    def test_origin_comes_before_other_remotes(self):
        self.git("remote", "add", "a-fork", "github.com:you/app.git")
        self.assertEqual(r.repo_slugs(), ["me/app", "you/app"])
        calls = self.fake_gh()
        self.recall()  # with --no-live
        self.assertEqual(calls, [])

    def test_a_login_in_the_remote_url_is_not_shown(self):
        for url, slug in [("https://bot:fakevalue1@git.host/app.git", "git.host/app"), ("https://bot:fakevalue1@github.com/Me/App", "me/app")]:
            with self.subTest(url):
                self.assertEqual(r.slug_of(url), slug)

    def test_a_missing_or_hanging_command_is_none(self):
        self.assertIsNone(r.run("no-such-command"))
        with mock.patch.object(r.subprocess, "run", side_effect=subprocess.TimeoutExpired("gh", 60)):
            self.assertIsNone(r.run("gh"))

    def test_coloured_output_of_gh_never_stops_the_digest(self):
        for raw in (None, "\x1b[1;37m[\x1b[m]", ""):
            with self.subTest(raw), mock.patch.object(r, "run", return_value=raw):
                self.assertIsNone(GH("pr", "list"))
        for name in ("CLICOLOR_FORCE", "GH_FORCE_TTY"):
            os.environ[name] = "1"
            self.assertIsNone(r.run("printenv", name))
        self.assertEqual(r.run("printenv", "CODEX_THREAD_ID"), "codex-current")

    def test_stashed_work_is_reported(self):
        self.commit("init")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        trees = [str(self.tmp / "removed"), str(self.repo)]
        self.assertEqual(r.live_worktrees(trees, []), ["- every worktree and branch is clean and pushed"])
        for name in ("a", "b"):
            (self.repo / name).write_text("x")
            self.git("stash", "-u")
        self.assertRegex("\n".join(r.live_worktrees(trees, [])), r"^- 2 stash entries, on no branch, the newest from \d{4}-\d\d-\d\d: git stash list$")
        run = r.run
        with mock.patch.object(r, "run", lambda *cmd, **kw: None if "stash" in cmd else run(*cmd, **kw)):
            self.assertEqual(r.live_worktrees(trees, []), ["- stashed work NOT checked, git stash list failed"])

    def test_masking_never_cuts_the_topic_off(self):
        # Masked before it is cut: the end of a token alone would not be recognised.
        cut = f"{'x ' * 300}ghp_{'a1B2' * 9} {'y' * 50} export"
        for name, text in (("short", "pwd=a pwd=b fix export"), ("cut", cut)):
            for args in ((), ("--session", name)):
                with self.subTest(name, args=args):
                    self.log(name, self.row(text), self.row(text, kind="assistant"))
                    out = self.recall("--topic", "export", *args)[1]
                    self.assertRegex(out, r"USER: .*export")
                    self.assertNotIn("a1B2", out)
                    self.log(name)

    def test_timeline_shows_what_a_summary_left_to_do(self):
        start = "1. Primary Request: the start " + "x " * 3000 + "7. Pending Tasks: quoted "
        for name, text, shown in [("listed", f"{start}\n7. **Pending Tasks**:\n- rename it", "SUMMARY: 7. **Pending Tasks**: - rename it"), ("free", "the start " + "x " * 3000 + "rename it", "rename it")]:  # fmt: skip
            with self.subTest(name):
                self.log(name, self.row(text, isCompactSummary=True))
                out = self.recall("--session", name)[1]
                self.assertIn(shown, out)
                self.assertNotIn("the start", out)
        self.assertIn("the start", self.recall("--session", "listed", "--topic", "primary")[1])
        self.assertIn("no entries match --topic", self.recall("--session", "listed", "--topic", "elephant")[1])
        self.assertNotIn("no entries match", self.recall("--session", "listed")[1])
        self.log("long", self.row(f"7. Pending Tasks: {'x ' * 1300} 9. Optional Next Step: ship it", isCompactSummary=True))
        self.assertIn("ship it", self.recall("--session", "long")[1])

    def test_an_edit_in_a_removed_worktree_has_the_repos_path(self):
        (self.repo / "src").mkdir()
        (self.repo / "src/a.py").write_text("x")
        (self.repo / ".claude").mkdir()
        for name in (".claude/settings.json", "README.md"):
            (self.repo / name).write_text("x")
        (self.repo / "old").mkdir()
        (self.repo / "old/src").write_text("x")
        self.git("add", ".")
        self.commit("init")
        self.git("rm", "-rq", "old")
        (self.repo / "new/src").mkdir(parents=True)
        roots = [str(self.repo)]
        for folder, target, shown in [
            ("feat/x", "feat/x/src/a.py", "src/a.py"),
            ("old", "old/src/a.py", "old/src/a.py"),  # a deleted part of the repo
            ("scratch", "scratch/new.py", "scratch/new.py"),  # never committed
            (".claude/worktrees/x", ".claude/worktrees/x/src/a.py", "src/a.py"),
            (".claude/worktrees/x", ".claude/worktrees/x/src/new.py", "src/new.py"),
            (".claude/worktrees/x", ".claude/worktrees/x/README.md", "README.md"),
            (".claude/worktrees/x/src", ".claude/worktrees/x/src/a.py", "src/a.py"),
            ("src", "src/a.py", "src/a.py"),
            ("new", "new/src/a.py", "new/src/a.py"),  # still there
        ]:
            with self.subTest(folder):
                self.assertEqual(r.repo_path(f"{self.repo}/{target}", roots, [f"{self.repo}/{folder}"]), shown)
        # The session need not have run in the removed worktree, which can be next to the checkout too.
        for removed in (self.repo / "feat/x", self.repo / ".claude/worktrees/x", self.tmp / "my repo-fix"):
            self.assertEqual(r.repo_path(f"{removed}/src/a.py", roots), "src/a.py")
        # Whatever branch has the file, its name, the folder this runs in and git's config.
        self.git("switch", "-qc", "other")
        (self.repo / "src/é.py").write_text("x")
        self.git("add", ".")
        self.commit("more")
        self.git("switch", "-q", "main")
        self.git("config", "diff.relative", "true")
        os.chdir(self.repo / "new")
        r.ever_tracked.cache_clear()
        self.assertEqual(r.repo_path(f"{self.tmp}/my repo-fix/src/é.py", roots), "src/é.py")
        # Deleted scratch folders are not the repo's, though a name in them is.
        for name in ("scratch-old/README.md", "notes/src/draft.md"):
            self.assertEqual(r.repo_path(f"{self.repo}/{name}", roots), name)
        self.assertEqual([r.repo_path(f"{self.tmp}/{name}", roots) for name in ("scratch-old/README.md", "scratch-old/src/a.py", "my repo-fix/new.txt")], [""] * 3)
        self.assertEqual(r.repo_path(f"{self.tmp}/my repo-fix/README.md", roots), "README.md")
        # Still there, so not a removed worktree.
        self.assertEqual(r.repo_path(f"{self.other}/src/a.py", roots), "")
        r.ever_tracked.cache_clear()
        with mock.patch.object(r, "run", lambda *a, **k: None), contextlib.redirect_stdout(io.StringIO()) as out:
            r.repo_path(f"{self.repo}/feat/x/src/a.py", roots)
        self.assertIn("NOT checked", out.getvalue())
        r.ever_tracked.cache_clear()
        # Outside every checkout, what git does not know is a scratch file.
        gone = f"{self.tmp}/gone"
        self.assertEqual([r.repo_path(f"{gone}/{name}", roots, [gone]) for name in ("src/a.py", "labels/queue.py")], ["src/a.py", ""])
        # A bare repo's folder has only worktrees in it, so nothing needs to be known to git.
        hub = self.tmp / "hub"
        self.git("init", "-q", "--bare", str(hub / ".bare"))
        self.assertEqual(r.repo_path(f"{hub}/feat/x/new.py", [str(hub)], [f"{hub}/feat/x"]), "new.py")
        self.assertEqual(r.repo_path(f"{hub}/feat/x/src/a.py", [str(hub)]), "src/a.py")

    def test_short_commands_are_requests(self):
        self.log("a", self.row(skill("/prs")), self.row(app("/effort")), self.row("ok"))
        _, out = self.recall()
        self.assertIn("USER: /prs\n", out)
        self.assertNotIn("/effort", out)

    def test_a_topic_matches_across_line_breaks(self):
        self.log("a", self.row("the csv\ndownload"))
        self.codex("cx", self.repo, self.event("user_message", message="the csv  download"))
        self.assertIn("2 sessions on the topic, of 2", self.recall("--topic", "csv download")[1])

    def test_titles(self):
        self.log("auto", self.row("hello there"), {"type": "ai-title", "aiTitle": "Speed up exports"})
        self.log("named", self.row("hello there"), {"type": "custom-title", "customTitle": "payments"}, {"type": "ai-title", "aiTitle": "Other"})
        _, out = self.recall()
        self.assertRegex(out, r"### auto .*  Speed up exports\n")
        self.assertRegex(out, r"### named .*  payments\n")
        self.assertIn("1 session on the topic", self.recall("--topic", "payments")[1])
        self.log("untitled", self.row("ok"), self.row(app("/effort")), self.row("migrate it"))
        out = self.recall("--limit", "0")[1]
        self.assertIn("- auto 2026-06-02 Speed up exports\n", out)
        self.assertIn("- untitled 2026-06-02 migrate it\n", out)

    def test_a_fork_older_than_its_original_never_hides_the_start(self):
        shared = [self.row("the goal"), self.row("the decision")]
        for name, mtime, text in (("fork", 1_800_000_000, "only in the fork"), ("orig", 1_800_000_100, "went on")):
            self.log(name, *shared, self.row(text))
            os.utime(self.tmp / f"claude/projects/p/{name}.jsonl", (mtime, mtime))
        _, out = self.recall()
        self.assertEqual(out.count("the goal"), 1)
        self.assertIn("note: shares log rows, shown only there: 2 with fork", out)
        _, out = self.recall("--session", "orig")
        for text in ("the goal", "the decision", "went on"):
            self.assertIn(text, out)
        self.assertNotIn("note:", out)

    def test_only_edits_that_happened_are_listed(self):
        def edit(name, path, key="file_path"):
            return {"type": "tool_use", "id": path, "name": name, "input": {key: str(self.repo / path)}}

        def result(path, failed):
            return {"type": "tool_result", "tool_use_id": path, "is_error": failed, "content": "x"}

        edits = [edit("Edit", "done.py"), edit("Write", "rejected.py"), edit("NotebookEdit", "plot.ipynb", "notebook_path")]
        results = [result("done.py", False), result("rejected.py", True), result("plot.ipynb", False)]
        self.log("a", self.row("go for it"), self.row("", kind="assistant", message={"content": edits}), self.row("", message={"content": results}))
        self.assertIn("edited: done.py, plot.ipynb\n", self.recall()[1])
        # Tools called from code are logged in rows of their own, which name no model either.
        virtual = {"isVirtual": True, "message": {"model": "<synthetic>", "content": [edit("Edit", "in_code.py"), ASK]}}
        self.log("a", self.row("go for it"), self.row("", kind="assistant", **virtual))
        out = self.recall()[1]
        self.assertIn("edited: in_code.py\n", out)
        self.assertIn(OPEN, out)

    def test_an_unreadable_log_is_named_not_fatal(self):
        self.log("a", self.row("asked here"))
        self.codex("cx", self.repo)
        projects, sessions = self.tmp / "claude/projects/p", self.tmp / "codex/sessions"
        for folder in (projects, sessions):
            (folder / "dangling.jsonl").symlink_to(self.tmp / "nowhere")
        for folder in (projects / "folder.jsonl", sessions / "folder.jsonl"):
            folder.mkdir()
            (folder / "x").write_text("x")  # some file systems give an empty folder size 0
        code, out = self.recall()
        self.assertEqual(code, 0)
        self.assertIn("asked here", out)
        self.assertIn("said in cx", out)
        self.assertIn("4 logs could not be read, so NOT checked", out)

    def test_an_empty_log_says_nothing_about_how_far_back_they_reach(self):
        self.log("a", self.row("hello there"))
        self.log("empty")
        os.utime(self.tmp / "claude/projects/p/empty.jsonl", (1_700_000_000, 1_700_000_000))
        self.assertIn("OLDEST CLAUDE LOG", self.recall()[1])

    def test_gone_folders_with_the_repos_name_are_named(self):
        self.log("a", self.row("hello there", cwd=self.tmp / "gone/app-fix"))
        self.log("b", self.row("hello there", cwd=self.tmp / "gone/apple"))
        _, out = self.recall()
        self.assertIn("2 other gone folders", out)
        self.assertIn(f"1 of them have its name in their path: {self.tmp}/gone/app-fix\n", out)

    def test_the_digest_keeps_the_last_messages_and_the_end_of_the_last_words(self):
        self.log("a", *(self.row(f"message {i}") for i in range(6)), self.row(f"{'x ' * 600}Shall I push it?", kind="assistant"))
        self.log("b", self.row("hello there"), self.row("subagent words", kind="assistant", isSidechain=True))
        _, out = self.recall()
        for i, shown in enumerate((True, False, False, True, True, True)):
            self.assertEqual(f"message {i}" in out, shown)
        self.assertIn("Shall I push it?", out)
        self.assertNotIn("subagent words", out)

    def test_annotations_are_not_run(self):
        # str | None fails on Python 3.9, which plain python3 still is on some machines.
        self.assertEqual(r.run.__annotations__["return"], "str | None")

    def test_outside_a_repo(self):
        os.chdir(self.tmp)
        self.assertEqual(self.recall()[0], 2)


if __name__ == "__main__":
    unittest.main()
