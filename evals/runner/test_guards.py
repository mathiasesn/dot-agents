"""Offline tests of what proxy.py refuses inside messages and what runner.py start refuses.
Run: python3 evals/runner/test_guards.py"""

import asyncio
import contextlib
import io
import json
import os
import socket
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import proxy as proxy_module
import runner
import test_proxy
from test_proxy import JUDGE, KEY, MODEL, TOKEN, USAGE, msg, user

TEXT = {"type": "text", "text": "x"}
REFERENCE = {"type": "tool_reference", "name": "a"}


def by_value(kind):
    return {"type": "tool_addition", "tool": {"type": "tool_definition", "definition": {"type": kind, "name": "t"}}}


def role(name, *blocks):
    return msg(messages=[{"role": "user", "content": "x"}, {"role": name, "content": list(blocks)}])


def result(*blocks):
    return {"type": "tool_result", "tool_use_id": "t", "content": list(blocks)}


def document(*blocks):
    return {"type": "document", "source": {"type": "content", "content": list(blocks)}}


class ProxyGuards(unittest.TestCase):
    def setUp(self):
        # An instance, not a base class: that would run the tests in test_proxy.py again.
        self.proxy = test_proxy.ProxyTest()
        self.addCleanup(lambda: self.assertTrue(self.proxy.doCleanups()))
        self.proxy.setUp()

    def refused(self, status, body):
        for path in ("/v1/messages", "/v1/messages/count_tokens"):
            with self.subTest(body=body, path=path):
                self.proxy.refused(status, body, path)

    def allowed(self, body):
        with self.subTest(body=body):
            self.proxy.ok(body)

    def test_tools_by_value(self):
        for kind in ("web_fetch_20250910", "web_search_20250305", "mcp_toolset"):
            block = by_value(kind)
            for body in (user(TEXT, block), role("system", block), role("assistant", block), msg(system=[block]),
                         user(result(block)), user(document(block)), user(result(document(block)))):
                self.refused(403, body)

    def test_tool_changes_only_by_reference(self):
        for kind in ("tool_addition", "tool_removal"):
            self.allowed(role("system", {"type": kind, "tool": REFERENCE}))
            for tool in (None, "a", [REFERENCE], {}, {"type": ["tool_reference"]},
                         {"type": "mcp_toolset_reference", "server_name": "s"}):
                self.refused(403, role("system", {"type": kind, "tool": tool}))
            self.refused(403, role("system", {"type": kind}))

    def test_unknown_blocks(self):
        for block in ({"type": "new_block"}, {"type": "container_upload", "file_id": "f"}, {"type": ["text"]},
                      {"type": None}, {"text": "x"}, {**TEXT, "type": "new_block", "role": "user"}):
            for body in (user(block), msg(system=[block]), user(result(block)), user(document(block))):
                self.refused(403, body)

    def test_known_blocks(self):
        search = {"type": "search_result", "source": "https://example.com", "title": "t", "content": [TEXT]}
        self.allowed(msg(system=[TEXT], messages=[
            {"role": "user", "content": [TEXT, search, document(TEXT)]},
            {"role": "assistant", "content": [
                {"type": "thinking", "thinking": "x", "signature": "s"}, {"type": "redacted_thinking", "data": "d"},
                {"type": "tool_use", "id": "t", "name": "a", "input": by_value("mcp_toolset")}]},
            {"role": "user", "content": [result({"type": "tool_reference", "tool_name": "a"}, search)]}]))
        self.refused(403, user({**search, "source": {"type": "url", "url": "https://example.com"}}))
        self.refused(403, user({**search, "content": [by_value("mcp_toolset")]}))

    def test_citations(self):
        cited = {"type": "char_location", "cited_text": "x", "document_index": 0}
        self.allowed(user({**TEXT, "citations": [cited]}, {**document(TEXT), "citations": {"enabled": True}}))
        web = {"type": "web_search_result_location", "url": "https://example.com", "cited_text": "x"}
        self.refused(403, user({**TEXT, "citations": [cited, web]}))

    def test_malformed_messages(self):
        for messages in (None, "x", {"role": "user", "content": [TEXT]}, ["x"], [[by_value("mcp_toolset")]]):
            self.refused(400, msg(messages=messages))

    def test_context_management(self):
        clear = [{"type": "clear_tool_uses_20250919"}, {"type": "clear_thinking_20251015", "keep": "all"}]
        for value in ({}, {"edits": []}, {"edits": clear}):
            self.allowed(msg(context_management=value))
        for edit in ({"type": "compact_20260112"}, {"type": "new_edit"}, {"type": ["clear_"]}, {}):
            self.refused(403, msg(context_management={"edits": [*clear, edit]}))
        for value in (None, "x", [], {"edits": None}, {"edits": {"type": "clear_x"}}, {"edits": ["clear_x"]}):
            self.refused(400, msg(context_management=value))


    def test_requests_at_once(self):
        proxy = self.proxy
        proxy.up.reply = proxy.held
        proxy.start()
        with ThreadPoolExecutor(4) as pool:
            jobs = [pool.submit(proxy.send, msg(system="HOLD")) for _ in range(4)]
            try:
                self.assertTrue(all(proxy.arrived.acquire(timeout=5) for _ in jobs))
                status, headers, _, entry = proxy.post()
                self.assertEqual((status, headers["retry-after"]), (429, "20"), entry)
                self.assertEqual(len(proxy.up.seen), 4)
                proxy.ok(msg(model=JUDGE))
                proxy.ok(path="/v1/messages/count_tokens")
            finally:
                proxy.release.set()
            self.assertEqual([job.result()[0] for job in jobs], [200] * 4)
        self.assertEqual([proxy.line()["status"] for _ in jobs], [200] * 4)
        proxy.ok()

    def test_a_lost_answer_costs_its_reservation(self):
        self.proxy.up.reply = lambda h, body: None  # closes the connection without a status line
        self.proxy.start(max_tokens=300)
        self.assertEqual(self.proxy.post(path="/v1/messages/count_tokens")[0], 502)
        for _ in range(3):
            status, _, _, entry = self.proxy.post(msg(max_tokens=100))
            self.assertEqual((status, entry["reason"]), (502, "no answer: counted 100 tokens"))
        self.proxy.refused(429, msg(max_tokens=1))

    def test_tokens_held_by_open_requests(self):
        proxy = self.proxy
        proxy.up.reply = proxy.held
        proxy.start(max_tokens=1000)
        with ThreadPoolExecutor(1) as pool:
            job = pool.submit(proxy.send, msg(max_tokens=600, system="HOLD"))
            try:
                self.assertTrue(proxy.arrived.acquire(timeout=5))
                self.assertEqual(proxy.post(msg(max_tokens=600))[1]["retry-after"], "20")
                self.assertNotIn("retry-after", proxy.post(msg(max_tokens=1001))[1])
            finally:
                proxy.release.set()
            self.assertEqual(job.result()[0], 200)
        proxy.line()
        proxy.ok(msg(max_tokens=600))

    def test_final_limits_have_no_retry_after(self):
        for limit in ({"max_requests": 1}, {"max_tokens": 110}):
            with self.subTest(limit=limit):
                self.proxy.start(**limit)
                self.proxy.ok()
                status, headers, _, _ = self.proxy.post()
                self.assertEqual(status, 429)
                self.assertNotIn("retry-after", headers)

    def test_max_tokens_is_a_positive_integer(self):
        for value in (0, -1, "5", True, None, 1.5):
            with self.subTest(value=value):
                self.proxy.refused(400, msg(max_tokens=value))
        body = msg()
        del body["max_tokens"]
        self.proxy.refused(400, body)

    def test_the_upstream_gets_what_was_checked(self):
        self.proxy.ok(b'{"model": "other-model", ' + json.dumps(msg()).encode()[1:])
        self.assertNotIn(b"other-model", self.proxy.up.seen[-1][3])

    def test_numbers_are_finite(self):
        for number in (b"NaN", b"Infinity", b"-Infinity", b"1e999"):
            with self.subTest(number=number):
                self.proxy.refused(400, b'{"temperature": ' + number + b", " + json.dumps(msg()).encode()[1:])

    def test_body_framing(self):
        self.proxy.start()
        body = json.dumps(msg()).encode()
        size = b"content-length: %d\r\n" % len(body)
        for name, framing in (("both", size + b"transfer-encoding: chunked\r\n"), ("two", size * 2),
                              ("short", b"content-length: %d\r\n" % (len(body) + 1))):
            with self.subTest(name), socket.create_connection(("127.0.0.1", self.proxy.port), 5) as conn:
                head = b"POST /v1/messages HTTP/1.0\r\nx-api-key: " + TOKEN.encode() + b"\r\n"
                conn.sendall(head + framing + b"\r\n" + body)
                conn.shutdown(socket.SHUT_WR)
                self.assertIn(b" 400 ", conn.makefile("rb").readline())
                self.assertEqual(self.proxy.line()["status"], 400)
        self.assertEqual(self.proxy.up.seen, [])

    def test_usage_that_cannot_be_trusted_stops_the_phase(self):
        for value in (-1, True, "44", 1.5):
            with self.subTest(value=value):
                self.proxy.up.reply = lambda h, body, v=value: test_proxy.answer(h, body={"usage": {**USAGE, "output_tokens": v}})
                self.proxy.start()
                self.proxy.post()
                self.proxy.refused(429)

    def test_errors_do_not_print_their_message(self):
        with contextlib.redirect_stderr(io.StringIO()) as printed:
            try:
                raise ValueError(KEY)
            except ValueError:
                proxy_module.Proxy.handle_error(mock.Mock(), None, ("127.0.0.1", 1))
        self.assertNotIn(KEY, printed.getvalue())
        self.assertIn("ValueError", printed.getvalue())

    def test_a_failed_connection_costs_nothing(self):
        with socket.create_server(("127.0.0.1", 0)) as unused:
            port = unused.getsockname()[1]
        self.proxy.start(max_tokens=100, upstream=f"http://127.0.0.1:{port}")
        for _ in range(2):
            self.assertEqual(self.proxy.post(msg(max_tokens=100))[0], 502)


class PastGuards(Exception):
    pass


class RunnerGuards(unittest.TestCase):
    def start(self, version="28.3.3", context="default", tool=runner.VERSIONS, **env):
        """runner.start with a stubbed Docker, up to the first thing it changes."""
        answers = {("docker", "version"): version, ("docker", "context"): context}

        def sh(*cmd, check=True):
            out = tool if cmd[0].endswith("/python") else answers[cmd[:2]]
            return SimpleNamespace(stdout=out + "\n", stderr="", returncode=0)

        with (tempfile.NamedTemporaryFile() as key, mock.patch.dict(os.environ), mock.patch.object(runner, "sh", sh),
              mock.patch.object(runner.shutil, "which", "/usr/bin/{}".format),
              mock.patch.object(runner.os, "umask", side_effect=PastGuards)):
            os.environ.pop("DOCKER_HOST", None)
            os.environ.update(env)
            run_dir = Path(key.name + "-run")
            try:
                runner.start(run_dir, key.name, "agent", "judge", 1, 1)
            finally:
                self.assertFalse(run_dir.exists())

    def test_leftover_trials_are_removed(self):
        for listed in ("p\ntrial\n", "trial\n"):  # the proxy is not on the network yet when start fails early
            calls = []

            def sh(*cmd, check=True, listed=listed, calls=calls):
                calls.append(cmd)
                return SimpleNamespace(stdout=listed if "ps" in cmd else "", stderr="", returncode=0)

            with self.subTest(listed=listed), mock.patch.object(runner, "sh", sh):
                self.assertEqual(runner.remove({"proxy": "p", "isolated_network": "i", "network": "n"}), [])
                self.assertEqual(calls[0][1:5], ("ps", "-a", "--filter", "network=i"))
                self.assertEqual(calls[1], ("docker", "rm", "-f", "-v", "p", "trial"))

    def test_other_skillevaluator_versions(self):
        for tool in ("skillevaluator 1.5.0, harbor 0.27.0", "skillevaluator 1.4.0, harbor 0.28.0", ""):
            with self.subTest(tool=tool), self.assertRaisesRegex(RuntimeError, "only checked with"):
                self.start(tool=tool)

    def test_stop_says_why_requests_were_refused(self):
        log = [{"status": 200, "model": MODEL, **USAGE}, {"status": 502, "model": MODEL, "reason": "no answer"},
               *[{"status": 429, "model": MODEL, "reason": "token limit"}] * 2]

        def sh(*cmd, check=True):
            out = {"logs": "\n".join(map(json.dumps, log)), "context": "default"}.get(cmd[1], "")
            return SimpleNamespace(stdout=out, stderr="", returncode=0)

        with (tempfile.TemporaryDirectory() as run_dir, mock.patch.object(runner, "sh", sh),
              mock.patch.dict(os.environ, DOCKER_HOST=""), contextlib.redirect_stdout(io.StringIO()) as printed):
            Path(run_dir, "runner.json").write_text('{"proxy": "p", "isolated_network": "i", "network": "n"}')
            runner.stop(run_dir)
        self.assertIn("requests=4 refused=2 ", printed.getvalue())
        self.assertIn("2x token limit\n1x no answer\n", printed.getvalue())

    def test_docker_version(self):
        for version in ("28.0.0", "28.3.3", "29.0.0-rc.1", "100.1"):
            with self.subTest(version=version), self.assertRaises(PastGuards):
                self.start(version)
        for version in ("27.5.1", "26.1.4", "9.0", "", "dev", "<no value>", "v28.1", "28abc"):
            with self.subTest(version=version), self.assertRaisesRegex(RuntimeError, "28 or newer"):
                self.start(version)

    def test_only_the_default_docker_socket(self):
        with self.assertRaisesRegex(RuntimeError, "DOCKER_HOST"):
            self.start(DOCKER_HOST="unix:///run/user/1000/docker.sock")
        for context in ("rootless", "desktop-linux", ""):
            with self.subTest(context=context), self.assertRaisesRegex(RuntimeError, "context"):
                self.start(context=context)
        with mock.patch.dict(os.environ, DOCKER_HOST="tcp://x"), self.assertRaisesRegex(RuntimeError, "DOCKER_HOST"):
            runner.stop("/nonexistent")


class NetworkGuards(unittest.TestCase):
    def start(self, *attached):
        """The env mode's start on an isolated network with these containers, without SkillEvaluator."""
        name = "skillevaluator.tier3.harbor.secure_docker_environment"
        parts = name.split(".")
        fakes = {".".join(parts[:end]): mock.MagicMock() for end in range(1, len(parts) + 1)}
        fakes[name].SkillEvaluatorSecureDockerEnvironment = type("Base", (), {})
        source = Path(runner.HERE, "src/eval_runner/environment.py").read_text()
        module = {}
        with mock.patch.dict(sys.modules, fakes):
            exec(compile(source, "environment.py", "exec"), module)
        env = object.__new__(module["IsolatedDockerEnvironment"])
        env._network, env.environment_dir = "n", Path("/nonexistent")
        env._inspect = mock.AsyncMock(return_value={
            "Name": "n", "Driver": "bridge", "Internal": True, "EnableIPv6": False,
            "Options": {"com.docker.network.bridge.gateway_mode_ipv4": "isolated"},
            "Containers": {name: {"Name": name} for name in attached}})
        asyncio.run(env.start(False))

    def test_only_the_proxy_is_attached(self):
        with self.assertRaisesRegex(RuntimeError, "proxy is not running"):
            self.start()
        with self.assertRaisesRegex(RuntimeError, "another trial is running.*killed run"):
            self.start("proxy", "leftover")
        with self.assertRaises(AttributeError):  # past the guard: the fake base class cannot start anything
            self.start("proxy")


if __name__ == "__main__":
    unittest.main()
