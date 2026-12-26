#!/usr/bin/env python3
"""Tests for skills/recall/scripts/recall.py."""

import contextlib
import io
import json
import os
import re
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
        self.git("init", "-q", "-b", "main", str(self.repo), cwd=self.tmp)
        self.git("remote", "add", "origin", "github.com:Me/App.git")
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.repo)
        self.count = 0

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

    def fake_gh(self, mine=(), others=(), commits=(), repo="me/app"):
        """Stub GitHub, honouring the author, the state, the number and the fields asked for."""
        calls = []

        def gh(*args):
            calls.append(args)
            fields = args[args.index("--json") + 1].split(",")
            if args[:2] == ("repo", "view"):
                return {"nameWithOwner": repo}
            if fields == ["commits"]:
                return {"commits": [{"oid": oid} for oid in commits]}
            if args[:2] == ("pr", "view"):
                found = [p for p in (*mine, *others) if str(p["number"]) == args[2]]
            else:
                found = [p for p in (mine if "@me" in args else (*mine, *others)) if "open" not in args or p["state"] == "OPEN"]
                found = found[: int(args[args.index("--limit") + 1])]
            found = [{k: v for k, v in p.items() if k in fields} for p in found]
            return (found[0] if found else None) if args[1] == "view" else found

        patch = mock.patch.object(r, "gh", gh)
        patch.start()
        self.addCleanup(patch.stop)
        return calls

    def pr(self, number, state="MERGED", branch="", title="", **extra):
        base = {"number": number, "title": title or f"change {number}", "state": state, "isDraft": False, "headRefName": branch or f"b{number}"}
        base |= {"headRefOid": "0" * 40, "updatedAt": "2026-05-01T00:00:00Z", "author": {"login": "me"}}
        return {**base, "mergeable": "MERGEABLE", "reviewDecision": "", "statusCheckRollup": [{"conclusion": "SUCCESS"}], **extra}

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
        for name in ("theirs", "theirs too"):
            self.log(name, self.row("work in theirs", cwd=self.tmp / "gone-other"), {**link, "prRepository": "x/y"})
        self.log("both", self.row("work in both", cwd=gone), {**link, "prRepository": "me/app"}, {**link, "prRepository": "x/y"})
        _, out = self.recall()
        self.assertIn("work in mine", out)
        self.assertIn("PRs: #7", out)
        self.assertNotIn("work in theirs", out)
        self.assertNotIn("work in both", out)
        self.assertIn(f"{gone} (1 sessions, e.g. both)", out)
        self.assertIn("1 other gone folders", out)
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
        self.codex("ours", self.repo)
        self.codex("other", self.other)
        self.codex("headless", self.repo, source="exec")
        self.codex("child", self.repo, source={"subagent": {}})
        self.codex("codex-current", self.repo)
        _, out = self.recall()
        self.assertIn("### ours (codex)", out)
        self.assertIn("said in ours", out)
        self.assertIn("1 sessions", out)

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
        self.assertIn("1 sessions on the topic, of 1", out)
        self.assertIn("edited: src/cache.py\n", out)
        self.assertIn("asked here\n", out)
        self.assertNotIn("too early", out)
        self.assertNotIn("elsewhere", out)

    def test_codex_work_in_a_removed_folder_is_shown_or_counted(self):
        self.codex("linked", self.tmp / "gone-a", git={"repository_url": "https://github.com/me/app.git"})
        self.codex("unlinked", self.tmp / "gone-b", git={})
        _, out = self.recall()
        self.assertIn("said in linked", out)
        self.assertIn("matched by its remote", out)
        self.assertNotIn("said in unlinked", out)
        self.assertIn("1 other gone folders", out)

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
        self.assertIn("earlier entries left out", out)
        self.assertLess(len(out), r.TIMELINE_CHARS + 1000)
        for args in (("--topic", "cache", "--session", "abc"), ("--topic", "cache")):
            with self.subTest(args):
                self.assertIn("the cache is broken", self.recall(*args)[1])
        self.assertNotIn("message 5", self.recall("--topic", "cache", "--session", "abc")[1])

    def test_says_how_far_back_the_logs_reach(self):
        self.assertIn("NO CLAUDE LOGS FOUND", self.recall()[1])
        self.log("a", self.row("hello there"))
        out = self.recall("--since", "all")[1]
        self.assertIn("LOGS START", out)
        self.assertNotIn("NO CLAUDE LOGS", out)
        self.log("old", self.row("written long ago"))
        os.utime(self.tmp / "claude/projects/p/old.jsonl", (1_700_000_000, 1_700_000_000))
        out = self.recall()[1]
        self.assertNotIn("LOGS START", out)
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
        self.log("a", self.row("design it together", entrypoint="cli"), self.row("a headless follow-up", entrypoint="sdk-cli"))
        _, out = self.recall()
        self.assertIn("design it together", out)
        self.assertNotIn("headless", out)

    def test_messages_typed_while_the_agent_worked(self):
        def queued(text, stamp, kind="human"):
            note = {"type": "queued_command", "commandMode": "prompt", "prompt": text, "origin": {"kind": kind}}
            return self.row("", kind="attachment", attachment=note, timestamp=stamp)

        self.log(
            "a",
            self.row("push it"),
            self.row("done", kind="assistant", timestamp="2026-06-02T12:00:00.000Z"),
            queued("do NOT push anything", "2026-06-02T11:00:00.000Z"),
            queued("push it", "2026-06-02T11:00:00.000Z"),
            queued("from another agent", "2026-06-02T11:00:00.000Z", "peer"),
        )
        _, out = self.recall("--session", "a")
        self.assertLess(out.index("do NOT push anything"), out.index("agent: done"))
        self.assertEqual(out.count("push it"), 1)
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
            ("invalid", {"is_error": True, "content": "<tool_use_error>bad input"}, None),
            ("answered", {"content": 'Your questions have been answered: "Drop the old table?"="No"'}, None),
        ]:
            for args in ((), ("--session", name)):
                with self.subTest(name=name, args=args):
                    self.dialog(name, result=result)
                    block = next(b for b in self.recall(*args)[1].split("### ") if b.startswith(f"{name} "))
                    if shown:
                        self.assertIn(shown, block)
                    else:
                        self.assertNotIn("Drop the old table?", block)
        # What the user typed next settles it for the digest.
        self.dialog("open", self.row("leave the table alone"))
        self.assertNotIn("NOT ANSWERED", self.recall()[1].split("### open ")[1].split("###")[0])

    def test_a_short_reply_to_the_last_words_is_shown(self):
        ask = self.row("Shall I push it?", kind="assistant")
        self.log("a", self.row("build the cache"), ask, self.row("no"), self.row("<command-name>/exit</command-name>"))
        _, out = self.recall()
        self.assertIn("USER (after that): no\n", out)
        self.assertNotIn("/exit", out)

    def test_commands_reminders_and_summaries(self):
        command = "<command-name>/review</command-name><command-args>PR #5</command-args>"
        summary = self.row("what came before", isCompactSummary=True)
        self.log("a", summary, self.row(command), self.row("fix it<system-reminder>noise</system-reminder>"))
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

    def test_bad_flags_are_usage_errors(self):
        for args in (("--since", "99999999d"), ("--limit", "-3"), ("--topic", "(")):
            with self.subTest(args), self.assertRaises(SystemExit) as stop, contextlib.redirect_stderr(io.StringIO()):
                r.main(["--no-live", *args])
            self.assertEqual(stop.exception.code, 2)

    def test_failed_gh_is_never_reported_as_no_prs(self):
        self.assertIn("NOT checked", r.live_prs(None, set(), None, "2026-06-01")[0])

    def test_live_prs_are_yours_or_linked(self):
        mine = [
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
        self.assertEqual([line.split(" [")[0] for line in out[:-1]], ["- #9 draft", "- #8 merged", "- #5 merged", "- #4 open"])
        self.assertIn("mergeable; no review decision; checks: 1 success", out[0])
        self.assertIn("by bob", out[3])
        self.assertEqual(out[-1], "- could not be read, check by hand: #2")
        self.assertIn("#6 merged", r.live_prs(fetched, set(), re.compile("csv"), "2026-06-01")[0])
        self.assertEqual(r.live_prs([], set(), None, "2026-06-01"), ["- none"])
        # The slow fields are only asked for where they are shown.
        self.assertNotIn("mergeable", next(c for c in calls if "all" in c)[-1])

    def test_an_old_open_pr_is_listed_and_the_cut_is_said(self):
        self.fake_gh([*(self.pr(n) for n in range(150, 1, -1)), self.pr(1, "OPEN")])
        out = r.live_prs(r.fetch_prs(), set(), None, "2026-06-01")
        self.assertIn("- #1 open", out[0])
        self.assertIn("only your 100 newest PRs", out[-1])

    def test_live_state_names_unsaved_work_and_a_merged_pr(self):
        (self.repo / "blåbær.txt").write_text("x")
        prs = [self.pr(7, branch="main")]
        del prs[0]["author"]
        line = f"- {self.repo} [main]: 1 uncommitted (blåbær.txt), 0 commits on no remote"
        self.assertEqual(r.live_worktrees([str(self.repo)], prs), [f"{line}; PR #7 merged"])
        # Someone else's PR from a branch with the same name.
        self.assertEqual(r.live_worktrees([str(self.repo)], [self.pr(7, branch="main")]), [line])

    def test_a_failed_git_status_is_said(self):
        self.assertIn("git status failed", r.live_worktrees([str(self.other)], [])[0])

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
        pr = self.pr(7, branch="forgotten")
        del pr["author"]
        self.fake_gh(commits=[first])
        self.assertIn("1 commits on no remote", r.live_worktrees(trees, [pr])[0])
        pr["headRefOid"] = self.git("rev-parse", "forgotten")
        self.assertEqual(r.live_worktrees(trees, [pr]), ["- every worktree and branch is clean and pushed"])

    def test_many_unpushed_branches_are_cut(self):
        self.commit("init")
        for i in range(r.BRANCH_LIMIT + 2):
            self.git("branch", f"b{i}")
        out = r.live_worktrees([str(self.repo)], [])
        self.assertEqual(sum("not checked out" in line for line in out), r.BRANCH_LIMIT)
        self.assertIn("older branches", out[-1])

    def test_outside_a_repo(self):
        os.chdir(self.other)
        self.assertEqual(self.recall()[0], 2)


if __name__ == "__main__":
    unittest.main()
