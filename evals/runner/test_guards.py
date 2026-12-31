import asyncio
import contextlib
import http.client
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import check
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
        self.proxy.up.reply = lambda h, body: None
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


    def test_stopping_logs_open_requests(self):
        proxy = self.proxy

        def held(h, body):
            with contextlib.suppress(OSError):
                proxy.held(h, body)

        proxy.up.reply = held
        proxy.start()

        def send():
            with contextlib.suppress(OSError, http.client.HTTPException):
                proxy.send(msg(system="HOLD"))

        with ThreadPoolExecutor(1) as pool:
            pool.submit(send)
            self.assertTrue(proxy.arrived.acquire(timeout=5))
            proxy.proc.terminate()
            entry = proxy.line()
        expected = {"status": 502, "model": MODEL, "reason": "stopped before the answer: usage unknown"}
        self.assertEqual(entry, expected)

    def test_the_answer_that_stops_the_phase_says_so(self):
        def cut(h, body):
            h.send_response(200)
            h.send_header("content-type", "application/json")
            h.send_header("content-length", "99")
            h.end_headers()
            h.wfile.write(b"{")

        for body, reply in ((msg(), lambda h, body: test_proxy.answer(h, body={})),
                            (msg(), cut),
                            (msg(stream=True), lambda h, body: test_proxy.sse(h, test_proxy.START))):
            with self.subTest(body=body):
                self.proxy.up.reply = reply
                self.proxy.start()
                self.assertEqual(self.proxy.post(body)[3]["reason"], "no usage: phase stopped")

    def test_a_key_file_holds_one_ascii_key(self):
        for text in (f"{KEY}\nsecond", f"{KEY} second", f"{KEY}é", f"{KEY}\x7f"):
            with self.subTest(text=text):
                self.proxy.write_key(text)
                done = subprocess.run(self.proxy.command(), capture_output=True, text=True, timeout=10, check=False)
                self.assertEqual((done.returncode, done.stdout), (1, ""))
                self.assertEqual(done.stderr, "error: the key file must hold one key in plain ASCII\n")


class PastGuards(Exception):
    pass


class RunnerGuards(unittest.TestCase):
    def start(self, version="28.3.3", context="default", tool=runner.VERSIONS, compose=0, run_dir=None, mode=0o600,
              models=("agent", "judge"), limits=(1, 1), **env):
        answers = {("docker", "version"): version, ("docker", "context"): context}

        def sh(*cmd, check=True):
            if cmd[0] == "env":
                self.assertEqual((cmd[1], cmd[3:]), ("-i", ("HOME=/nonexistent", "docker", "compose", "version")))
                return SimpleNamespace(stdout="", stderr="", returncode=compose)
            out = tool if cmd[0].endswith("/python") else answers[cmd[:2]]
            return SimpleNamespace(stdout=out + "\n", stderr="", returncode=0)

        with (tempfile.NamedTemporaryFile() as key, mock.patch.dict(os.environ), mock.patch.object(runner, "sh", sh),
              mock.patch.object(runner.shutil, "which", "/usr/bin/{}".format),
              mock.patch.object(runner.os, "umask", side_effect=PastGuards)):
            os.environ.pop("DOCKER_HOST", None)
            os.environ.update(env)
            os.chmod(key.name, mode)
            run_dir = Path(run_dir or key.name + "-run")
            try:
                runner.start(run_dir, key.name, *models, *limits)
            finally:
                self.assertFalse(run_dir.exists())

    def test_bad_arguments(self):
        for mode in (0o644, 0o640, 0o400):
            with self.subTest(mode=mode), self.assertRaisesRegex(RuntimeError, "mode 0600"):
                self.start(mode=mode)
        for limits in ((0, 1), (1, 0), (-1, 1)):
            with self.subTest(limits=limits), self.assertRaisesRegex(RuntimeError, "limits must be positive"):
                self.start(limits=limits)
        for models in (("", "judge"), ("agent", " ")):
            with self.subTest(models=models), self.assertRaisesRegex(RuntimeError, "model IDs"):
                self.start(models=models)
        with tempfile.TemporaryDirectory() as parent:
            for name in ("a b", "a:b", "a,b"):
                with self.subTest(name=name), self.assertRaisesRegex(RuntimeError, "must not contain"):
                    self.start(run_dir=Path(parent, name))
            Path(parent, ".git").write_text("gitdir: elsewhere")
            with self.assertRaisesRegex(RuntimeError, "Git work tree"):
                self.start(run_dir=Path(parent, "run"))
            Path(parent, ".git").unlink()
            Path(parent, ".git").mkdir()
            Path(parent, ".git/HEAD").touch()
            with self.assertRaisesRegex(RuntimeError, "Git work tree"):
                self.start(run_dir=Path(parent, "sub/run"))

    def test_compose_is_installed_system_wide(self):
        with self.assertRaisesRegex(RuntimeError, "Compose must be installed system-wide"):
            self.start(compose=1)

    @contextlib.contextmanager
    def phase(self, fail=None, venv=None):
        calls = []

        def sh(*cmd, check=True):
            calls.append(cmd)
            if cmd[1] == fail:
                raise RuntimeError("no luck")
            out = {"version": "28.3.3", "context": "default", "logs": '{"listening": 8080}'}.get(cmd[1], runner.VERSIONS)
            return SimpleNamespace(stdout=out, stderr="", returncode=0)

        with (tempfile.TemporaryDirectory() as parent, mock.patch.dict(os.environ, DOCKER_HOST=""),
              mock.patch.object(runner, "sh", sh), mock.patch.object(runner, "make_venv", side_effect=venv),
              mock.patch.object(runner.shutil, "which", "/usr/bin/{}".format), mock.patch.object(runner.os, "umask")):
            key, run_dir = Path(parent, "key"), Path(parent, "run")
            key.write_text(KEY)
            key.chmod(0o600)
            yield calls, run_dir, lambda: runner.start(run_dir, key, "agent", "judge", 1, 1)

    def test_start_isolates_the_network_and_keeps_the_key_out(self):
        with self.phase() as (calls, run_dir, start):
            names = start()
            for path in run_dir.rglob("*"):
                if path.is_file():
                    self.assertNotIn(KEY, path.read_text())
        create = next(cmd for cmd in calls if cmd[1:3] == ("network", "create") and names["isolated_network"] in cmd)
        gateway = "com.docker.network.bridge.gateway_mode_ipv4=isolated"
        self.assertLessEqual({"--internal", "--ipv6=false", gateway}, set(create))
        proxy = " ".join(next(cmd for cmd in calls if cmd[1] == "create"))
        for option in ("--read-only", "--cap-drop ALL", "--security-opt no-new-privileges", "--memory 1g"):
            self.assertIn(f" {option} ", proxy)

    def test_a_failed_start_removes_what_it_made(self):
        with self.phase(fail="start") as (calls, run_dir, start):
            with self.assertRaisesRegex(RuntimeError, "no luck"):
                start()
            names = json.loads((run_dir / "runner.json").read_text())
        self.assertTrue(any(cmd[1] == "rm" and names["proxy"] in cmd for cmd in calls))
        for network in (names["isolated_network"], names["network"]):
            self.assertTrue(any(cmd[1:3] == ("network", "rm") and network in cmd for cmd in calls), network)

    def test_a_failed_venv_says_what_to_do(self):
        with self.phase(venv=RuntimeError("no luck")) as (_, run_dir, start):
            with self.assertRaisesRegex(RuntimeError, f"no luck\n{run_dir} is incomplete: delete it"):
                start()

    def test_run_uses_only_the_phase_environment(self):
        env = {"PATH": "/phase/bin", "ANTHROPIC_API_KEY": TOKEN}
        with (tempfile.TemporaryDirectory() as run_dir, mock.patch.dict(os.environ, ANTHROPIC_API_KEY=KEY, MINE="x"),
              mock.patch.object(runner.os, "execve") as execve):
            Path(run_dir, "env.json").write_text(json.dumps(env))
            runner.run(run_dir, ["skill", "--env-mode", "docker", "--n-concurrent", "9"])
        _, command, given = execve.call_args.args
        self.assertEqual(given, env)
        self.assertEqual(command[-4:], ["--env-mode", "docker-isolated", "--n-concurrent", "1"])

    def test_leftover_trials_are_removed(self):
        for listed in ("p\ntrial\n", "trial\n"):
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
               {"status": 200, "model": MODEL, "reason": "no usage"}, *[{"status": 401, "model": MODEL}] * 3,
               *[{"status": 429, "model": MODEL, "reason": "token limit"}] * 2]

        def sh(*cmd, check=True):
            out = {"logs": "\n".join(map(json.dumps, log)), "context": "default"}.get(cmd[1], "")
            return SimpleNamespace(stdout=out, stderr="", returncode=0)

        with (tempfile.TemporaryDirectory() as run_dir, mock.patch.object(runner, "sh", sh),
              mock.patch.dict(os.environ, DOCKER_HOST=""), contextlib.redirect_stdout(io.StringIO()) as printed):
            Path(run_dir, "runner.json").write_text('{"proxy": "p", "isolated_network": "i", "network": "n"}')
            runner.stop(run_dir)
        self.assertIn("requests=8 refused=2 ", printed.getvalue())
        self.assertIn("3x upstream status 401\n2x token limit\n1x no answer\n1x no usage\n", printed.getvalue())

    def stop(self, running="true", removed=0):
        def sh(*cmd, check=True):
            out = {"inspect": running, "context": "default"}.get(cmd[1], "")
            code = removed if "rm" in cmd else 0
            return SimpleNamespace(stdout=out + "\n", stderr="in use", returncode=code)

        with (tempfile.TemporaryDirectory() as run_dir, mock.patch.object(runner, "sh", sh),
              mock.patch.dict(os.environ, DOCKER_HOST=""), contextlib.redirect_stdout(io.StringIO()),
              contextlib.redirect_stderr(io.StringIO()) as printed):
            Path(run_dir, "runner.json").write_text('{"proxy": "p", "isolated_network": "i", "network": "n"}')
            runner.stop(run_dir)
        return printed.getvalue()

    def test_stop_says_what_it_could_not_remove(self):
        with self.assertRaisesRegex(RuntimeError, "not removed: .*in use"):
            self.stop(removed=1)

    def test_stop_says_that_the_proxy_was_gone(self):
        self.assertEqual(self.stop(), "")
        self.assertIn("had already stopped", self.stop(running="false"))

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
    def setUp(self):
        name = "skillevaluator.tier3.harbor.secure_docker_environment"
        parts = name.split(".")
        fakes = {".".join(parts[:end]): mock.MagicMock() for end in range(1, len(parts) + 1)}
        self.base = SimpleNamespace(start=mock.AsyncMock(), stop=mock.AsyncMock(), upload_dir=mock.AsyncMock())
        fakes[name].SkillEvaluatorSecureDockerEnvironment = type("Base", (), {
            "__init__": lambda self: None, "start": self.base.start, "upload_dir": self.base.upload_dir})
        source = Path(runner.HERE, "src/eval_runner/environment.py").read_text()
        module = {}
        with mock.patch.dict(sys.modules, fakes):
            exec(compile(source, "environment.py", "exec"), module)
        with mock.patch.dict(os.environ, EVAL_RUNNER_NETWORK="x-isolated"):
            self.env = module["IsolatedDockerEnvironment"]()
        self.addCleanup(self.env._network_dir.cleanup)
        self.env.environment_dir = Path("/nonexistent")
        self.env.stop = self.base.stop

    def start(self, *attached, networks=("x-isolated",), later=("x-proxy", "trial"), **changes):
        network = {
            "Name": "x-isolated", "Driver": "bridge", "Internal": True, "EnableIPv6": False,
            "Options": {"com.docker.network.bridge.gateway_mode_ipv4": "isolated"},
            "Containers": {name: {"Name": name} for name in attached}, **changes}
        joined = {"Containers": {name + "-id": {"Name": name} for name in later}}
        self.env._inspect = mock.AsyncMock(side_effect=[network, dict.fromkeys(networks), joined])
        self.env._raw_service_container_ids = mock.AsyncMock(return_value=["trial-id"])
        asyncio.run(self.env.start(False))

    def test_only_the_proxy_is_attached(self):
        for attached in ((), ("leftover",), ("x-proxy-2",)):
            with self.subTest(attached=attached), self.assertRaisesRegex(RuntimeError, "proxy is not running"):
                self.start(*attached)
        with self.assertRaisesRegex(RuntimeError, "another trial is running.*killed run"):
            self.start("x-proxy", "leftover")
        self.base.start.assert_not_called()
        self.start("x-proxy")
        self.base.start.assert_called_once()

    def test_the_network_is_isolated(self):
        for change in ({"Name": "other"}, {"Driver": "macvlan"}, {"Internal": False}, {"EnableIPv6": True},
                       {"Options": None}, {"Options": {"com.docker.network.bridge.gateway_mode_ipv4": "nat"}}):
            with self.subTest(change=change), self.assertRaisesRegex(RuntimeError, "is not isolated"):
                self.start("x-proxy", **change)
        self.base.start.assert_not_called()

    def test_the_trial_is_only_on_that_network(self):
        for networks in ((), ("other",), ("x-isolated", "bridge")):
            with self.subTest(networks=networks), self.assertRaisesRegex(RuntimeError, "not attached to exactly"):
                self.start("x-proxy", networks=networks)
        self.assertEqual(self.base.stop.call_count, 3)

    def test_no_other_trial_joined_during_the_start(self):
        for later in (("x-proxy", "trial", "other"), ("trial", "other"), ("trial",)):
            with self.subTest(later=later), self.assertRaisesRegex(RuntimeError, "another trial joined"):
                self.start("x-proxy", later=later)
        self.assertEqual(self.base.stop.call_count, 3)

    def test_a_multi_step_task(self):
        with tempfile.TemporaryDirectory() as task:
            self.env.environment_dir = Path(task, "environment")
            Path(task, "steps").mkdir()
            with self.assertRaisesRegex(RuntimeError, "multi-step"):
                self.start("x-proxy")
        self.base.start.assert_not_called()

    def test_a_compose_file_in_the_task(self):
        with tempfile.TemporaryDirectory() as task:
            self.env.environment_dir = Path(task)
            Path(task, "docker-compose.yaml").touch()
            with self.assertRaisesRegex(RuntimeError, "its own docker-compose.yaml"):
                self.start("x-proxy")

    def test_the_trial_has_no_raw_sockets(self):
        compose = json.loads(self.env._network_file.read_text())
        self.assertEqual(compose["services"]["main"]["cap_drop"], ["NET_RAW"])

    def upload(self, target, *codes):
        steps = mock.Mock()
        steps.compose = mock.AsyncMock(side_effect=[SimpleNamespace(return_code=code) for code in codes])
        self.base.upload_dir.reset_mock()
        steps.attach_mock(self.base.upload_dir, "upload")
        self.env._run_docker_compose_command = steps.compose
        try:
            asyncio.run(self.env.upload_dir("/x", target))
        finally:
            self.done = [call.args[0][0] if call[0] == "compose" else call[0] for call in steps.mock_calls]

    def test_restart_and_clear_before_the_graders(self):
        for target in ("/tests", "/tests/"):
            self.upload(target, 0, 0)
            self.assertEqual(self.done, ["restart", "exec", "upload"])
            clear = self.env._run_docker_compose_command.call_args_list[1].args[0]
            self.assertEqual(clear, ["exec", "-T", "-u", "root", "main", "rm", "-rf", "/tests"])
        self.upload("/skills")
        self.assertEqual(self.done, ["upload"])
        for codes, error in (((1,), "restart"), ((0, 1), "clear")):
            with self.subTest(codes=codes), self.assertRaisesRegex(RuntimeError, error):
                self.upload("/tests", *codes)
            self.assertNotIn("upload", self.done)


class StagedCheck(unittest.TestCase):
    def test_a_failed_trial_is_not_ok(self):
        refusal = {"status": 400, "reason": "body is not JSON"}
        for is_error, logged, state in ((False, {}, "ok"), (True, {}, "FAIL"), (False, refusal, "FAIL")):
            with (self.subTest(is_error=is_error, logged=logged), tempfile.TemporaryDirectory() as root,
                  contextlib.redirect_stdout(io.StringIO())):
                source = Path(root, "source")
                source.mkdir()
                checker = check.Check(Path(root), [source])
                events = [{"subtype": "init", "claude_code_version": check.VERSION}, {"type": "result", "is_error": is_error}]

                def evaluate(run_dir, skill, out, *flags, timeout, events=events, logged=logged):
                    for name, lines in ((out / "agent/claude-code.txt", events),
                                        (out / "verifier/custom_reward.json", [{"overall": 0}]),
                                        (run_dir / "upstream.jsonl", [{"model": check.AGENT}]),
                                        (run_dir / "usage.jsonl", [logged])):
                        name.parent.mkdir(parents=True, exist_ok=True)
                        name.write_text("\n".join(map(json.dumps, lines)))
                    return 0, ""

                with (mock.patch.object(checker, "runner", contextlib.nullcontext),
                      mock.patch.object(checker, "evaluate", evaluate), mock.patch.object(runner, "sh")):
                    checker.staged(0, source)
                self.assertEqual(checker.results["staged-0"], state)


if __name__ == "__main__":
    unittest.main()
