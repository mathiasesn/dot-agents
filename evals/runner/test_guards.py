"""Offline tests of what proxy.py refuses inside messages and what runner.py start refuses.
Run: python3 evals/runner/test_guards.py"""

import os
import socket
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import runner
import test_proxy
from test_proxy import msg, user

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
            self.assertEqual(self.proxy.post(msg(max_tokens=100))[0], 502)
        self.proxy.refused(429, msg(max_tokens=1))

    def test_a_failed_connection_costs_nothing(self):
        with socket.create_server(("127.0.0.1", 0)) as unused:
            port = unused.getsockname()[1]
        self.proxy.start(max_tokens=100, upstream=f"http://127.0.0.1:{port}")
        for _ in range(2):
            self.assertEqual(self.proxy.post(msg(max_tokens=100))[0], 502)


class PastGuards(Exception):
    pass


class RunnerGuards(unittest.TestCase):
    def start(self, version="28.3.3", context="default", **env):
        """runner.start with a stubbed Docker, up to the first thing it changes."""
        answers = {("docker", "version"): version, ("docker", "context"): context}

        def sh(*cmd, check=True):
            return SimpleNamespace(stdout=answers[cmd[:2]] + "\n", stderr="", returncode=0)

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
        calls = []

        def sh(*cmd, check=True):
            calls.append(cmd)
            return SimpleNamespace(stdout="p\ntrial\n" if "ps" in cmd else "", stderr="", returncode=0)

        with mock.patch.object(runner, "sh", sh):
            self.assertEqual(runner.remove({"proxy": "p", "isolated_network": "i", "network": "n"}), [])
        self.assertEqual(calls[0][1:5], ("ps", "-a", "--filter", "network=i"))
        self.assertEqual(calls[1], ("docker", "rm", "-f", "-v", "p", "trial"))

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


if __name__ == "__main__":
    unittest.main()
