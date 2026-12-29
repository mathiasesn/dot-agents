#!/usr/bin/env python3
"""Tests for skills/retro/scripts/mine_sessions.py."""

import contextlib
import io
import json
import re
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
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
                path = Path(tmp) / (f"{name}.jsonl" if "/" in name else f"proj/{name}.jsonl")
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
                row("8", "from an older headless run", promptSource=None, entrypoint="sdk-cli"),
                row("11", "from the Agent SDK", promptSource=None, entrypoint="sdk-py"),
                row("9", "summary of the session", isCompactSummary=True),
                row("10", "from the SDK in the app", promptSource="sdk", entrypoint="claude-desktop"),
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

    def test_counts_every_way_a_person_sends_a_message(self):
        desktop = {"promptSource": "sdk", "entrypoint": "claude-desktop", "origin": {"kind": "human"}}
        for extra in ({"promptSource": "queued"}, {"promptSource": "suggestion_accepted"}, {"promptSource": None}, desktop):
            with self.subTest(extra):
                _, out, _ = self.run_main({"a": [row("1", "hello", **extra)]})
                self.assertIn("1 messages in 1 sessions", out)

    def test_messages_typed_in_vs_code(self):
        code = {"promptSource": "sdk", "entrypoint": "claude-vscode"}
        file = "<ide_opened_file>The user opened a.py</ide_opened_file>"
        _, out, _ = self.run_main({"a": [row("1", f"{file}\nrename it", **code), row("2", "task done", origin={"kind": "peer"}, **code), row("4", "noise", promptSource="system", entrypoint="claude-vscode")], "b": [row("3", "rename it")]})
        self.assertIn("2 messages in 2 sessions", out)
        self.assertIn("2    2 sessions  rename it", out)

    def test_counts_dialog_answers(self):
        def dialog(uuid, answers):
            return row(uuid, [{"type": "tool_result", "content": "answered"}], promptSource=None, toolUseResult={"answers": answers})

        code, out, _ = self.run_main({
            "a": [dialog("1", {"Push the branch?": "Yes", "Post the replies?": "No"})],
            "b": [dialog("2", {"What next?": ["Push it", "Run the tests"]})],
        })
        self.assertEqual(code, 0)
        self.assertIn("0 messages and 4 dialog answers in 2 sessions; 3 were approvals", out)
        self.assertIn("2    2 sessions  commit, push or PR  (e.g. a, b)", out)
        self.assertNotIn("post, reply", out)

    def test_only_messages_from_two_sessions_are_repeated(self):
        _, out, _ = self.run_main({"a": [row("1", "only here"), row("2", "only here"), row("3", "both")], "b": [row("4", "both")]})
        self.assertNotIn("only here", out)
        self.assertIn("2    2 sessions  both  (e.g. a, b)", out)

    def test_project_takes_a_name_or_a_path(self):
        logs = {"-home-x-my-app/a": [row("1", "hello")], "-home-x-other/b": [row("2", "hello")]}
        for project in ("my-app", "my_app", "my.app", "/home/x/my_app/"):
            with self.subTest(project):
                self.assertIn("1 messages in 1 sessions", self.run_main(logs, "--project", project)[1])
        code, _, err = self.run_main(logs, "--project", "owner/my-app")
        self.assertEqual(code, 1)
        self.assertIn("no project folder matches 'owner/my-app'", err)

    def test_since(self):
        now = datetime(2026, 6, 30, 12, tzinfo=timezone.utc)
        self.assertEqual(m.parse_since("30d", now), now - timedelta(days=30))
        self.assertEqual(m.parse_since("2026-06-01", now), datetime(2026, 6, 1, tzinfo=timezone.utc))
        for value in ("99999999d", "9999999999999d", "1w"):
            with self.subTest(value), self.assertRaises(m.argparse.ArgumentTypeError):
                m.parse_since(value, now)

    def test_posting_outranks_pushing(self):
        _, out, _ = self.run_main({"a": [row("1", "yes, push and post")]})
        self.assertRegex(out, r"1 +1 sessions  post, reply or re-request")

    def test_picks(self):
        for text, picks in [
            ("1", 1),
            ("1, 3", 1),
            ("2) push", 1),
            ("3 tests fail, why?", 0),
            ("2.5 seconds is too slow", 0),
            ("1. fix the login\n2. the logout is broken too", 0),
            ("1. don't push", 0),
            ("yes, but do not push", 0),
        ]:
            with self.subTest(text):
                self.assertIn(f"; {picks} were approvals", self.run_main({"a": [row("1", text)]})[1])

    def test_commands_and_reminders(self):
        _, out, _ = self.run_main({"a": [
            row("1", "<command-name>/retro</command-name><command-args>x</command-args>"),
            row("2", [{"type": "text", "text": "<system-reminder>noise</system-reminder>"}]),
            row("3", '<pasted_content id="0f74">noise</pasted_content id="0f74">'),
        ]})
        self.assertRegex(out, r"1  /retro  \(e\.g\. a\)")
        self.assertIn("0 messages", out)
        # A message that quotes a command is a message.
        _, out, _ = self.run_main({"a": [
            row("1", "<command-message>retro</command-message>\n<command-name>/retro</command-name>"),
            row("2", "why did <command-name>/clear</command-name> run?"),
        ]})
        self.assertIn("1 messages", out)
        self.assertIn("/retro", out)
        self.assertNotIn("/clear", out)

    def test_words_next_to_what_the_app_writes(self):
        block = "<preview-annotation-context>noise</preview-annotation-context>"
        texts = [f"{block}\nrename it", "<user-card>a</user-card>", block, "<bash-stdout>noise</bash-stdout>", "<local-command-stdout>noise", "[Request interrupted by user]"]
        sessions = {name: [row(f"{name}{i}", text) for i, text in enumerate(texts)] for name in "ab"}
        _, out, _ = self.run_main(sessions)
        self.assertIn("4 messages in 2 sessions", out)
        self.assertIn("2 sessions  rename it", out)
        self.assertIn("2 sessions  <user-card>", out)
        self.assertNotIn("noise", out)

    def test_keeps_prose_about_secrets(self):
        for text in (
            "The token is expired, should I refresh it?",
            "is the token revoked, or is the secret stale?",
            "the secret is stale",
            "the token is revoked",
            "the secret key is in the vault",
            "the token: should we rotate it?",
            "API key: do we need a new one?",
            "the token is passed to curl",
            "the token is stored as a CI variable",
            "the token is set to expire in May",
            "the token is missing: should I add it?",
            "the secret access key is not set",
            "gh secret set NAME --body-file x",
            "tool --access-key-id x",
            "`GH_TOKEN` is unset in CI",
            "the **secret** is in the vault",
            "**API keys:** rotate them",
            "**Token:** if it expires, log in again",
            "**Password:** never, ever reuse one",
            "deploy to ASIA_PACIFIC_SOUTHEAST_1",
            "the secret-key rotation",
            "password = None",
            'token = os.environ["GH_TOKEN"]',
            'token = os.getenv("GH_TOKEN")',
            'token: str = os.getenv("GH_TOKEN")',
            "def f(token: str | None = None):",
            'if token or "x" in name:',
            "check_token || exit 1",
            "the token is not valid",
            "the token is no, not that",
            'fields = ["password", "token"]',
            'os.getenv("DB_PASSWORD", None)',
            'read("password", name)',
            'token = os.getenv(\n    "GH_TOKEN"\n)',
            'connect(token=os.environ["GH_TOKEN"]), then go on',
            "`GH_TOKEN`: a token with repo scope",
            "`API_KEY`: the key the server reads",
            "- **`.secrets`**: the file",
        ):
            with self.subTest(text):
                self.assertEqual(m.redact(text), text)

    def test_keeps_a_default_of_none(self):
        self.assertIn("None", m.redact("def f(token: str = None):"))
        self.assertIn("os.Getenv", m.redact('token := os.Getenv("TOKEN")'))

    def test_masks_no_more_than_the_value(self):
        for text, kept in [
            ('{"password": "a b", "user": "bob"}', '{"password [masked], "user": "bob"}'),
            ("password: |\n  a b\n  c\nuser: bob", "password [masked]\nuser: bob"),
            ('f(os.getenv("DB_PASSWORD", "a b"), x)', 'f(os.getenv("DB_PASSWORD [masked]), x)'),
            ("password: " + "a" * 600 + "END", "password [masked]"),
            ("password: |\n  a\n\n  b\n\nuser: bob", "password [masked]\nuser: bob"),
            ("token: aB3= password: aB4", "token [masked] password [masked]"),
            ('curl "https://x/api?token=aB3=" -H "Accept: json"', 'curl "https://x/api?token [masked]" -H "Accept: json"'),
            ('the token is fakevalue1 and "npm test" fails', 'the token [masked] and "npm test" fails'),
            ("the secret is fakevalue1 && [merged #12] is open", "the secret [masked] && [merged #12] is open"),
            ('-password = old_name\n+user = "bob smith"\n+timeout = 5', '-password [masked]\n+user = "bob smith"\n+timeout = 5'),
            ('password: hunter2 then run "make test"', 'password [masked] then run "make test"'),
            ('password: hunter2. Then "make test"', 'password [masked] Then "make test"'),
            ('password = x # see "docs"', 'password [masked] # see "docs"'),
            ('password = "x", user = "bob"', 'password [masked], user = "bob"'),
            ('is the token fakevalue1?" Then "go on"', 'is the token fakevalue1?" Then "go on"'),
            ('"is the token is fakevalue1?" Then "go on"', '"is the token [masked]?" Then "go on"'),
            ('{"token":"a","note":"go on"}', '{"token [masked],"note":"go on"}'),
            ("API_KEY_PROD=fakevalue1", "API_KEY_PROD [masked]"),
            ("password = " + " + ".join(["'part'"] * 150) + "\nuser: bob", "password [masked]\nuser: bob"),
            ("\"say 'x' token=aB3\" -H \"a b\"", "\"say 'x' token [masked]\" -H \"a b\""),
            ("a `Cookie: a=b` is sent; go on", "a `Cookie: a=[masked]` is sent; go on"),
            ("run `f --token abc` or `g h`", "run `f --token [masked]` or `g h`"),
            ('password = a or "' + "a word " * 100 + '"', "password [masked]"),
            ('password = f("' + "a word " * 100 + '", "a b")', "password [masked]"),
            ('{"url":"http://host:8080","email":"a@b.com"}', '{"url":"http://host:8080","email":"a@b.com"}'),
            ("curl http://localhost:3000?next=a@b.com", "curl http://localhost:3000?next=a@b.com"),
            ("run `TOKEN=x y`s and `go`", "run `TOKEN [masked]`s and `go`"),
            ("run `TOKEN: x`s and `b`", "run `TOKEN [masked]`s and `b`"),
            ("tokens: 5000 and cost fell. Should I merge?", "tokens [masked] and cost fell. Should I merge?"),
            ("The secret is used by CI. Rotate it?", "The secret is used by CI. Rotate it?"),
            ("curl http://localhost:$port/@vite/client", "curl http://localhost:$port/@vite/client"),
            ("curl http://db:$PORT/@vite/client", "curl http://db:$PORT/@vite/client"),
            ("curl http://localhost:$PORT/@vite/client", "curl http://localhost:$PORT/@vite/client"),
            ("curl http://localhost:${PORT}/@vite/client", "curl http://localhost:${PORT}/@vite/client"),
            ("curl http://localhost:{port}/@vite/client", "curl http://localhost:{port}/@vite/client"),
            ("curl http://[::1]:3000/@vite/client", "curl http://[::1]:3000/@vite/client"),
            ('echo "token=abc"$X\nDelete the "old" one?', 'echo "token [masked]"$X\nDelete the "old" one?'),
            ("curl http://localhost:3000/x@2x.png", "curl http://localhost:3000/x@2x.png"),
            ('{"url":"http://host","path":"a/b@c.com"}', '{"url":"http://host","path":"a/b@c.com"}'),
            ("https://me:s3cret@host/x?mail=a@b.com", "https[masked]host/x?mail=a@b.com"),
            ("token: abc 'see below\nStep 2\nit's done", "token [masked]\nStep 2\nit's done"),
            ('token: abc "see below\n\nStep 2\n5" wide', 'token [masked]\n\nStep 2\n5" wide'),
            ("password: hunter2 or ask Bob about #12, don't wait?", "password [masked] or ask Bob about #12, don't wait?"),
            ("the token is set to fakevalue1. Push it?", "the token [masked] Push it?"),
            ('DB_PASS="${P:-"x"}", user = "bob"', 'DB_PASS [masked], user = "bob"'),
            ("DB_PASS=abc", "DB_PASS [masked]"),
            ("token_count = len(x) + 1  # why?", "token_count = len(x) + 1  # why?"),
            ("<total_tokens>12</total_tokens>", "<total_tokens>12</total_tokens>"),
            ("send <token> to it", "send <token> to it"),
            ("ssh://some-long-user-name@host/x", "ssh://some-long-user-name@host/x"),
            ('url = "?token=", "a b"', 'url = "?token [masked], "a b"'),
            ("all_passes = 3, db_passes = 3", "all_passes = 3, db_passes = 3"),
            ("two_pass = True", "two_pass = True"),
            ("TESTS_PASS: 14, ALL_PASS = True", "TESTS_PASS: 14, ALL_PASS = True"),
            ("docker run -u 1000:1000 img", "docker run -u 1000:1000 img"),
            ("the token is now abc + the rest", "the token [masked] + the rest"),
            ("```\nPassword:\n```\n\nShould I push?\n```\nb\n```", "```\nPassword:\n```\n\nShould I push?\n```\nb\n```"),
            ("```\nPassword:\n```\nPush it?", "```\nPassword:\n```\nPush it?"),
            ("~~~\nPassword:\n~~~\nPush it?", "~~~\nPassword:\n~~~\nPush it?"),
            ("```\nPassword:\n```\nRun `make` and tell me, ok?", "```\nPassword:\n```\nRun `make` and tell me, ok?"),
            ("docker login --password-stdin ghcr.io", "docker login --password-stdin ghcr.io"),
            ("```\nPassword:\n```\nShould I push?", "```\nPassword:\n```\nShould I push?"),
            ("~~~\nPassword:\n~~~\nShould I push?", "~~~\nPassword:\n~~~\nShould I push?"),
            ("```\na\n```\nPassword:\n```\nb\n```\nPush it?", "```\na\n```\nPassword [masked]\nPush it?"),
            ("rotate aws_secret_access_key in May", "rotate aws_secret_access_key in May"),
            ("the token:\n```\na\n```\ngo on", "the token [masked]\ngo on"),
            ("curl http://db.local:3000#a@b.com", "curl http://db.local:3000#a@b.com"),
            ("password = f(" + "a, " * 200 + '"a b")', "password [masked]"),
            ('if (token == abc) "hello there" stays', 'if (token [masked] "hello there" stays'),
            ('password = a or it"s fine\nnext "q" line\nlast', 'password [masked]\nnext "q" line\nlast'),
            ("max_tokens = a or 4096  # why?", "max_tokens = a or 4096  # why?"),
            ("tests pass: 12, bypass: 3", "tests pass: 12, bypass: 3"),
            ("Cookie: id=abc; b=c and fails", "Cookie: id=[masked] and fails"),
            ("<token>a b</token> go on", "<token [masked]</token> go on"),
            ('password = "x" or "y"\nuser = "bob"', 'password [masked]\nuser = "bob"'),
            ('f(token=a or "x")\ng()', "f(token [masked])\ng()"),
            ("password: hunter2 or ask Bob\ngo on", "password [masked] or ask Bob\ngo on"),
            ("password: hunter2, or ask Bob", "password [masked] or ask Bob"),
            ("TOKEN=abc && git push", "TOKEN [masked] && git push"),
            ('f(token="x"); g("a b")', 'f(token [masked]); g("a b")'),
            ("password: x if it's y that's all", "password [masked] if it's y that's all"),
            ('if (token == x) { f("a b") }', 'if (token [masked] { f("a b") }'),
            ("the password is fakevalue1 if you ask Bob", "the password [masked] if you ask Bob"),
            ("the password is fakevalue1 or ask Bob", "the password [masked] or ask Bob"),
            ("password: (see below", "password [masked] below"),
            ("(the token is fakevalue1?)", "(the token [masked]?"),
            ("password: it's fakevalue1 that's all", "password [masked] fakevalue1 that's all"),
            ("password: (see below. Then " + "go on " * 100, "password [masked] below. Then " + "go on " * 100),
        ]:
            with self.subTest(text[:40]):
                self.assertEqual(m.redact(text), kept)

    def test_masks_secrets(self):
        for text, secret in [
            ("the token is expired: fakevalue1", "fakevalue1"),
            ("password: should", "should"),
            ("password: should-fakevalue1", "fakevalue1"),
            ("the password is saved: fakevalue1", "fakevalue1"),
            ("the token is set to fakevalue1", "fakevalue1"),
            ("the token is now set to: fakevalue1", "fakevalue1"),
            ("the API key is stored as fakevalue1", "fakevalue1"),
            ("the password is changed to fakevalue1", "fakevalue1"),
            ("the password is not valid: fakevalue1", "fakevalue1"),
            ("password: Winter2024 or try with fakevalue1", "fakevalue1"),
            ('password = a or not b or "fakevalue"', "fakevalue"),
            ('token = env or raise Err ("fakevalue")', "fakevalue"),
            ("password: a or maybe try 'fakevalue'", "fakevalue"),
            ("secret access key: fakevalue1", "fakevalue1"),
            ("secret key: fakevalue1", "fakevalue1"),
            ("AWS Secret Access Key [None]: fakevalue1", "fakevalue1"),
            ("AWS Secret Access Key [****************ABCD]: fakevalue1", "fakevalue1"),
            ("redis-cli -h cache -a fakevalue1 ping", "fakevalue1"),
            ("az storage --account-key fakevalue1", "fakevalue1"),
            ("mc --access-key fakevalue1", "fakevalue1"),
            ("tool --api_key fakevalue1", "fakevalue1"),
            ("tool --secret_key=fakevalue1", "fakevalue1"),
            ("tool --secretKey fakevalue1", "fakevalue1"),
            ("curl -sSu me:fakevalue1 https://host", "fakevalue1"),
            ("curl -sfu me:fakevalue1 https://host", "fakevalue1"),
            ("gh secret set NAME --body fakevalue1", "fakevalue1"),
            ("gh secret set NAME --repo a/b -b 'my fakevalue1'", "fakevalue1"),
            ('DB_PASSWORD="${DB_PASSWORD:-"fakevalue1"}"', "fakevalue1"),
            ('DB_PASSWORD="${DB_PASSWORD:-"my fakevalue1"}"', "fakevalue1"),
            ('DB_PASSWORD="${DB_PASSWORD-"it\'s fakevalue1"}"', "fakevalue1"),
            ("use password: hunter2hunter2", "hunter2hunter2"),
            ("**Password:** fakevalue1", "fakevalue1"),
            ("**password**: fakevalue1", "fakevalue1"),
            ("`DB_PASSWORD`: fakevalue1", "fakevalue1"),
            ("the key " + "sk_" + "live_" + "a" * 24, "a" * 24),
            ("publish with " + "npm_" + "a" * 36, "a" * 36),
            ("the token is abc123xyz", "abc123xyz"),
            ("the password is: fakevalue1", "fakevalue1"),
            ("the token is = fakevalue1", "fakevalue1"),
            ("**Token:** Bearer fakevalue1", "fakevalue1"),
            ("the token is: Bearer fakevalue1", "fakevalue1"),
            ("Token: `Bearer fakevalue1`", "fakevalue1"),
            (r'send {\"token\": \"Bearer fakevalue1\"}', "fakevalue1"),
            ("**API key:** Basic fakevalue1", "fakevalue1"),
            ("passphrase: fakevalue1", "fakevalue1"),
            ("gpg --passphrase fakevalue1", "fakevalue1"),
            ("AccountKey=fakevalue1", "fakevalue1"),
            ("use " + "whsec_" + "a" * 32, "a" * 32),
            ("use " + "ASIA" + "Q7" * 8, "Q7" * 8),
            ("post to https://hooks.slack.com/services/" + "T00/B00/fakevalue1", "fakevalue1"),
            ("post to https://hooks.slack.com/workflows/" + "T00/fakevalue1", "fakevalue1"),
            ("post to https://hooks.slack.com/triggers/" + "T00/fakevalue1", "fakevalue1"),
            ("the key " + "rk_" + "live_" + "a" * 24, "a" * 24),
            ("use " + "AKIA" + "Q7" * 8, "Q7" * 8),
            ("**Password:** hunter2", "hunter2"),
            ('password := "fakevalue1"', "fakevalue1"),
            ('if password == "fakevalue1"', "fakevalue1"),
            ("'password' => 'fakevalue1'", "fakevalue1"),
            ('password: str = "fakevalue1"', "fakevalue1"),
            ('password: str | None = "fakevalue1"', "fakevalue1"),
            ('password: Union[str, None] = "fakevalue1"', "fakevalue1"),
            ('password: Dict[str, List[str]]="fakevalue1"', "fakevalue1"),
            ('password: list[str] | dict[str, str] | None = "fakevalue1"', "fakevalue1"),
            ('password: Annotated[str, Field(min_length=8)] = "fakevalue1"', "fakevalue1"),
            ('token = os.getenv("TOKEN","fakevalue1")', "fakevalue1"),
            ('password = os.getenv("DB_PASSWORD", "fakevalue1")', "fakevalue1"),
            ('password: str = os.environ.get("PW", "a) fakevalue1")', "fakevalue1"),
            ('password = None or "fakevalue1"', "fakevalue1"),
            ('password = os.environ["A"] or os.getenv("B") or "fakevalue1"', "fakevalue1"),
            ("`DB_PASSWORD`: `fakevalue`", "fakevalue"),
            ("password: None-fakevalue1", "fakevalue1"),
            ('password = os.environ.get(\n    "PW",\n    "fakevalue1",\n)', "fakevalue1"),
            ('password = args.password or "fakevalue1"', "fakevalue1"),
            ('password = cfg.get("pw") or other or "fakevalue1"', "fakevalue1"),
            ('password = None or getenv("PW", "fakevalue1")', "fakevalue1"),
            ('token = env("T", "fakevalue1")', "fakevalue1"),
            ('password = "" or "fakevalue1"', "fakevalue1"),
            ('password: process.env.PW || "fakevalue1"', "fakevalue1"),
            ('password = process.env.PW??"fakevalue1"', "fakevalue1"),
            ('password = process.env.PW ?? "fakevalue1"', "fakevalue1"),
            (r"password = 'ab\'cd fakevalue1'", "fakevalue1"),
            ('connect(process.env.DB_PASSWORD || "fakevalue1")', "fakevalue1"),
            ('connect(os.getenv("DB_PASSWORD") or "fakevalue1")', "fakevalue1"),
            (r'send {"password": "ab\"cd fakevalue1"}', "fakevalue1"),
            ('password = f"my fakevalue1"', "fakevalue1"),
            (r'send {\"password\": \"my fakevalue1\"}', "fakevalue1"),
            ('password = {"a": {"b": "fakevalue1"}}', "fakevalue1"),
            ('{"password": {"value": "my fakevalue1"}}', "fakevalue1"),
            ('os.environ["DB_PASSWORD"] = "fakevalue1"', "fakevalue1"),
            ("headers['X-Api-Key']='fakevalue1'", "fakevalue1"),
            ('os.getenv("API_TOKEN", "fakevalue1")', "fakevalue1"),
            ('env.setdefault(\n    "app.password",\n    "my fakevalue1"\n)', "fakevalue1"),
            ("password: |\n  a b\n  fakevalue1", "fakevalue1"),
            ("password: >-\n  fakevalue1", "fakevalue1"),
            ("private_token: -----BEGIN RSA " + "PRIVATE KEY-----\nfakevalue1", "fakevalue1"),
            ("the password is no-fakevalue1", "fakevalue1"),
            ("password: |\n  a b\n\n  fakevalue1", "fakevalue1"),
            ('password: str | None="my fakevalue1"', "fakevalue1"),
            ('password = getenv("P") ?: "my fakevalue1"', "fakevalue1"),
            ("password = a or fakevalue1", "fakevalue1"),
            ("RABBITMQ_DEFAULT_PASS=fakevalue1", "fakevalue1"),
            ("ssh://app.user:12345#fakevalue1@host/x", "fakevalue1"),
            ("the token:\n```\nfakevalue1\n```", "fakevalue1"),
            ("**Token:**\n```sh\na\nfakevalue1", "fakevalue1"),
            ("password: ```fakevalue1```", "fakevalue1"),
            ("```\npassword: ```fakevalue1```", "fakevalue1"),
            ("the token:\n~~~\nfakevalue1\n~~~", "fakevalue1"),
            ("Wrap it in ``` first.\nPassword:\n```\nfakevalue1\n```", "fakevalue1"),
            ("````\n```\n````\nPassword:\n```\nfakevalue1\n```", "fakevalue1"),
            ("~~~\n```\n~~~\nPassword:\n```\nfakevalue1\n```", "fakevalue1"),
            ("~~~\nPassword:\n```\nfakevalue1\n```\n~~~", "fakevalue1"),
            ("  ```npm test```\nPassword:\n```\nfakevalue1\n```", "fakevalue1"),
            ("```\n```python\nx\n```\nPassword:\n```\nfakevalue1\n```", "fakevalue1"),
            ("```\nx\n``` done\nPassword:\n```\nfakevalue1\n```", "fakevalue1"),
            ("```\nx\n````\nPassword:\n```\nfakevalue1\n```", "fakevalue1"),
            ("1. ```sh\n   x\n   ```\nPassword:\n```\nfakevalue1\n```", "fakevalue1"),
            ("see: ```\nx\n```\nPassword:\n```\nfakevalue1\n```", "fakevalue1"),
            ("```\nx\nPassword:\n```\nfakevalue1\n```", "fakevalue1"),
            ("```\nx\n```\npassword: ```fakevalue1", "fakevalue1"),
            ("```\nx\n```\nPassword:\n```\nfakevalue1", "fakevalue1"),
            ("```\nx\n```\nPassword:\n```\nmy own fakevalue1", "fakevalue1"),
            ("Wrap it in ``` first.\nPassword:\n```\nmy fakevalue1\n```", "fakevalue1"),
            ("```\nx\npassword: ```\nmy own fakevalue1", "fakevalue1"),
            ("```\nx\nPassword:\n```my own fakevalue1```", "fakevalue1"),
            ("> Password:\n> ```\n> fakevalue1\n> ```", "fakevalue1"),
            ("the new password is now fakevalue1", "fakevalue1"),
            ("the token is currently: fakevalue1", "fakevalue1"),
            ("````\n```\n````\nPassword:\n````\nfakevalue1\n````", "fakevalue1"),
            ("the token:\n````\n```\nfakevalue1\n````", "fakevalue1"),
            ("docker login --password-stdin <<< fakevalue1", "fakevalue1"),
            ("x --token-stdin <<< 'my fakevalue1'", "fakevalue1"),
            ("password:\npass-fakevalue1", "fakevalue1"),
            ("TOKENS=1234,fakevalue1", "fakevalue1"),
            ("MONGO_PASS=1234fakevalue1", "fakevalue1"),
            ("MONGO_PASS=123456", "123456"),
            ("curl -u 1000:1000fakevalue1 x", "fakevalue1"),
            ("x --password \\\n  fakevalue1", "fakevalue1"),
            ("x --password=\\\n  fakevalue1", "fakevalue1"),
            ("export PASSWORD=\\\nfakevalue1", "fakevalue1"),
            ("sshpass -p \\\n fakevalue1", "fakevalue1"),
            ("send Bearer \\\n fakevalue1", "fakevalue1"),
            ("Authorization: ApiKey \\\n fakevalue1", "fakevalue1"),
            ("curl -u \\\n me:fakevalue1", "fakevalue1"),
            ("aws configure set aws_secret_access_key \\\n fakevalue1fakevalue1", "fakevalue1"),
            ("gh auth login --with-token <<< fakevalue1", "fakevalue1"),
            ("export PASSWORD=$'my fakevalue1'", "fakevalue1"),
            ("PASSWORD=a+$'my fakevalue1'", "fakevalue1"),
            ('PASSWORD=a+f"my fakevalue1"', "fakevalue1"),
            ("password:\nfakevalue1", "fakevalue1"),
            ("clone https://me:123#fakevalue1@host/x", "fakevalue1"),
            ("clone https://me:1,fakevalue1@host/x", "fakevalue1"),
            ('log("), password="#fakevalue1"', "fakevalue1"),
            ('Cookie: a=1; b="my fakevalue1"', "fakevalue1"),
            ('Cookie: b="my fakevalue1"; c=1', "fakevalue1"),
            ("password = a and fakevalue1", "fakevalue1"),
            ("password = a if b else fakevalue1", "fakevalue1"),
            ("password = await fakevalue1", "fakevalue1"),
            ("password = new fakevalue1", "fakevalue1"),
            ('password = x ?\n  "my fakevalue1" : y', "fakevalue1"),
            ('password = "a" . "my fakevalue1"', "fakevalue1"),
            ('url = "?password="+"my fakevalue1"', "fakevalue1"),
            ('5 " wide, password="my fakevalue1"', "fakevalue1"),
            ('url = "?password="."my fakevalue1"', "fakevalue1"),
            ("DB_PASS=fakevalue1", "fakevalue1"),
            ('{"name": "DB_PASSWORD", "value": "my fakevalue1"}', "fakevalue1"),
            ("- name: DB_PASSWORD\n  value: fakevalue1", "fakevalue1"),
            ("<password>my fakevalue1</password>", "fakevalue1"),
            ('password: Option<String> = Some("my fakevalue1")', "fakevalue1"),
            ("Authorization: ApiKey fakevalue1", "fakevalue1"),
            ("clone https://fakevalue1fakevalue1@host/x", "fakevalue1"),
            ("sshpass -p 'my fakevalue1' ssh", "fakevalue1"),
            ('echo "DB_PASSWORD=my fakevalue1" >> .env', "fakevalue1"),
            ("password=`my fakevalue1` ok", "fakevalue1"),
            ('token = getenv("T") or "-----BEGIN ' + "PRIVATE KEY-----\nabc\nfakevalue1", "fakevalue1"),
            ('password = env.P ||\n  "my fakevalue1"', "fakevalue1"),
            ('password = env.P\n  || "my fakevalue1"', "fakevalue1"),
            ('password = env.P\n  ?? a\n  ?? "my fakevalue1"', "fakevalue1"),
            ('password = f("P") or\n  "my fakevalue1"', "fakevalue1"),
            ('password = "a" +\n  "my fakevalue1"', "fakevalue1"),
            ('password = "a"\n  + b\n  + "my fakevalue1"', "fakevalue1"),
            ('password = a ? "x"\n  : "my fakevalue1"', "fakevalue1"),
            ('password = "a".concat("my fakevalue1")', "fakevalue1"),
            ('password = "a%s" % "my fakevalue1"', "fakevalue1"),
            ('password = "a" "my fakevalue1"', "fakevalue1"),
            ('password = a and "my fakevalue1"', "fakevalue1"),
            ('password = a && "my fakevalue1"', "fakevalue1"),
            ('password = "a" & "my fakevalue1"', "fakevalue1"),
            ('password = a or "my\nfakevalue1"', "fakevalue1"),
            ('password = "x" if a is b else "my fakevalue1"', "fakevalue1"),
            ('password = a or new Secret("my fakevalue1")', "fakevalue1"),
            ('password = "x" + f(my key, "a") + "my fakevalue1"', "fakevalue1"),
            ('password = a! || "my fakevalue1"', "fakevalue1"),
            ("password = a || `my fakevalue1`", "fakevalue1"),
            ("password = `my fakevalue1`", "fakevalue1"),
            ('url = "?password=" + "my fakevalue1"', "fakevalue1"),
            ("clone https://me:p@fakevalue1@host/x", "fakevalue1"),
            ("clone https://me:p/fakevalue1@host/x", "fakevalue1"),
            ("clone https://me:p$x/fakevalue1@host/x", "fakevalue1"),
            ("clone https://me:$x/fakevalue1@host/x", "fakevalue1"),
            ("clone https://me:a&b?c:d/fakevalue1@host/x", "fakevalue1"),
            ("redis://:a/b|fakevalue1@cache:6379", "fakevalue1"),
            ("ssh://app:2024'fakevalue1@host/x", "fakevalue1"),
            ('ssh://app:12"fakevalue1@host/x', "fakevalue1"),
            ('<env value="PASSWORD=my fakevalue1"/>', "fakevalue1"),
            ("'PASSWORD=my fakevalue1'/bin", "fakevalue1"),
            ("'PASSWORD=my fakevalue1'x", "fakevalue1"),
            ('set "password=ab fakevalue1"… then', "fakevalue1"),
            ('echo "DB_PASSWORD=${P:-"fakevalue1"}"', "fakevalue1"),
            ("'password=ab'fakevalue1'", "fakevalue1"),
            ("password = a or new fakevalue1", "fakevalue1"),
            ("password = a or b or fakevalue1", "fakevalue1"),
            ("password = a or b if fakevalue1", "fakevalue1"),
            ("the token is setfakevalue1", "fakevalue1"),
            ("the '90s token=Zq9x'fakevalue1", "fakevalue1"),
            ("the '90s token=Zq9x'-fakevalue1", "fakevalue1"),
            ("aws configure set aws_secret_access_key fakevalue1fakevalue1", "fakevalue1"),
            ("aws configure set aws_session_token fakevalue1fakevalue1", "fakevalue1"),
            ("PRIVATE_KEY=fakevalue1", "fakevalue1"),
            ("Cookie: a=b; session=fakevalue1", "fakevalue1"),
            ('["mysql", "--password", "fakevalue1"]', "fakevalue1"),
            ('a " pipe\npassword = x or "my fakevalue1"', "fakevalue1"),
            ('token != "my fakevalue1"', "fakevalue1"),
            ('token !== "my fakevalue1"', "fakevalue1"),
            ('token ||= "my fakevalue1"', "fakevalue1"),
            ('token ??= "my fakevalue1"', "fakevalue1"),
            ('token += "my fakevalue1"', "fakevalue1"),
            ('password: await get("my fakevalue1")', "fakevalue1"),
            ('token = new Secret("my fakevalue1")', "fakevalue1"),
            ('password = decrypt ("my fakevalue1")', "fakevalue1"),
            ("password: !secret fakevalue1", "fakevalue1"),
            ('password = "x" if env == "dev" else "my fakevalue1"', "fakevalue1"),
            ('password = "x" if env["K"] else "my fakevalue1"', "fakevalue1"),
            ('{"cmd": "{\\"password\\": \\"a\\\\\\"fakevalue1\\"}"}', "fakevalue1"),
            ('config("DB_PASSWORD", cast=str, default="my fakevalue1")', "fakevalue1"),
            ("password = " + " + ".join(["'part'"] * 15 + ["'fakevalue1'"]), "fakevalue1"),
            ("password: |\n\n  fakevalue1", "fakevalue1"),
            ("password: |2-\n  fakevalue1", "fakevalue1"),
            ("password: | # note\n  fakevalue1", "fakevalue1"),
            ("password: |\r\n  a\r\n\r\n  fakevalue1\r\n", "fakevalue1"),
            ("secret: |\n  -----BEGIN RSA " + "PRIVATE KEY-----\n  DEK-Info: x\n\n  fakevalue1", "fakevalue1"),
            ('client_secret="-----BEGIN ' + "PRIVATE KEY-----\nfakevalue1", "fakevalue1"),
            ("config('SECRET_KEY', default='fakevalue1')", "fakevalue1"),
            ('getenv("DB_PASSWORD_PROD", f"my fakevalue1")', "fakevalue1"),
            ('getenv("DB_PASSWORD") or f"my fakevalue1"', "fakevalue1"),
            ('password: str="my fakevalue1"', "fakevalue1"),
            ('password: "a" + "my fakevalue1"', "fakevalue1"),
            ('password = a+"my fakevalue1"', "fakevalue1"),
            ('password = a+"fakevalue1', "fakevalue1"),
            ('password = "x" if dev else "my fakevalue1"', "fakevalue1"),
            ('password = dev ? "x" : "my fakevalue1"', "fakevalue1"),
            ('password = dev and "my fakevalue1"', "fakevalue1"),
            ("AKIA" + "Q7" * 8 + "_backup.csv", "Q7" * 8),
            ("password=ab(k)fakevalue1", "fakevalue1"),
            ("password=ab{k l}fakevalue1", "fakevalue1"),
            ("password: ab[2]fakevalue1", "fakevalue1"),
            ("password=ab(fakevalue1", "fakevalue1"),
            ("password=ab)fakevalue1", "fakevalue1"),
            ('password=ab(c)) or "my fakevalue1"', "fakevalue1"),
            ("password=ab||fakevalue1", "fakevalue1"),
            ('password = process.env.PW||"my fakevalue1"', "fakevalue1"),
            ('token = cfg.get(key("a"), "my fakevalue1")', "fakevalue1"),
            ('password = (os.getenv("A") or "my fakevalue1")', "fakevalue1"),
            ('password = os.environ["A"].strip() or "my fakevalue1"', "fakevalue1"),
            ('password = vault.read(path)["pw"] or "my fakevalue1"', "fakevalue1"),
            ("password = f(x) or a or b('my fakevalue1')", "fakevalue1"),
            ('login(password=a or f("my fakevalue1"))', "fakevalue1"),
            ('password = """my fakevalue1"""', "fakevalue1"),
            ("login --password = fakevalue1", "fakevalue1"),
            ("login --password=fakevalue1", "fakevalue1"),
            ("secret-key: fakevalue1", "fakevalue1"),
            ("client-secret-key=fakevalue1", "fakevalue1"),
            ("tool --secret-key fakevalue1", "fakevalue1"),
            ("aws --secret-access-key fakevalue1", "fakevalue1"),
            ("log in with ghp_" + "a" * 24, "a" * 24),
            ("clone https://me:s3cret@host/x", "s3cret"),
            ("redis://:s3cret@host", "s3cret"),
            ("export OPENAI_API_KEY=fakevalue1", "fakevalue1"),
            ("AWS_SECRET_ACCESS_KEY=fakevalue1", "fakevalue1"),
            ("CLIENT_SECRET: fakevalue1", "fakevalue1"),
            ('send {"password": "two words"}', "two words"),
            (r'send {\"password\": \"fakevalue1\"}', "fakevalue1"),
            ("Authorization: Bearer fakevalue1", "fakevalue1"),
            ("Authorization: Basic fakevalue1", "fakevalue1"),
            ("login --password fakevalue1", "fakevalue1"),
            ("deploy --auth-token 'two words'", "two words"),
            ("curl -u me:fakevalue1 https://host", "fakevalue1"),
            ("use glpat-" + "a" * 20, "a" * 20),
            ("use AIza" + "a" * 35, "a" * 35),
            ("jwt eyJhbGci.eyJzdWIi.c2lnbmF0", "c2lnbmF0"),
            ("-----BEGIN RSA " + "PRIVATE KEY-----\nfakevalue1", "fakevalue1"),
            ("-----BEGIN PGP " + "PRIVATE KEY BLOCK-----\n\nfakevalue1", "fakevalue1"),
            ("PuTTY-User-Key-File-" + "3: ssh-ed25519\nPrivate-Lines: 1\nfakevalue1", "fakevalue1"),
        ]:
            with self.subTest(text):
                _, out, _ = self.run_main({"a": [row("1", text)], "b": [row("2", text)]})
                self.assertIn("[masked]", out)
                self.assertNotIn(secret, out)

    def test_a_long_separator_line_is_masked_fast(self):
        def reference():
            start = time.process_time()  # not the time other programs take
            re.findall(r"(?:[a-z]|\d)+?_|\s", "secret 1 " * 100_000)
            return time.process_time() - start

        # A limit in seconds fails on a slow CPU, so the limit is a multiple of plain regex work.
        # Masking takes 21 to 25 times the reference, on Python 3.11 to 3.14.
        before = reference()
        start = time.process_time()
        m.redact("-" * 20_000)
        m.redact("http://a:b/" * 60_000)
        m.redact("http://a:" + "b/" * 60_000)
        m.redact("token:\n~~~x~~~\n" * 10_000)
        m.redact("secret_" * 5_000)
        m.redact("token: str[]" * 5_000)
        m.redact("password: " + "a[]|" * 5_000)
        m.redact('token = os.getenv("a" ' * 3_000)
        m.redact("token: None or " * 5_000)
        m.redact("token: " + "a or " * 10_000)
        m.redact("token: " + "a||" * 10_000)
        m.redact("token: " + 'f("a", ' * 5_000)
        m.redact("token = f(" + 'b"a", ' * 60 + ")")
        m.redact("token = f(" + '""' * 60)
        m.redact("token=(" * 5_000)
        m.redact("token={" * 5_000)
        m.redact('("token' * 5_000)
        m.redact("token: |\n a\n" * 5_000)
        m.redact("token: |\n" + " \n" * 50_000)
        m.redact("token: |\n \n\n" * 5_000)
        m.redact("token: a+" * 5_000)
        m.redact("token: a if " * 5_000)
        m.redact("token=a or " * 5_000)
        m.redact("token: a if b else " * 5_000)
        m.redact("token: a `" * 5_000)
        m.redact("token: a or be good " * 5_000)
        m.redact("token is not " * 5_000)
        m.redact("gh secret set " * 5_000)
        m.redact("redis-cli " * 5_000)
        m.redact('token="${X:-" ' * 5_000)
        m.redact(r'token: \"a ' * 5_000)
        m.redact('token: "a" ' * 5_000)
        m.redact("token: " + '"a"' * 10_000)
        m.redact("token: " + 'a"' * 10_001)
        m.redact("token: '" + "\\" * 20_001)
        for head, unit in (("password=x", "\n "), ("token = abc", "\n"), ("password=x", '\\"'), ("token: a or ", "\n ")):
            m.redact(head + unit * 20_000 + "y")
        spent = time.process_time() - start
        self.assertLess(spent / (before + reference()), 50)

    def test_empty_period_and_missing_root(self):
        self.assertEqual(self.run_main({"a": []})[0], 1)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(m.main(["--root", "/nonexistent"]), 2)


if __name__ == "__main__":
    unittest.main()
