"""Offline tests of proxy.py against a fake upstream. Run: python3 evals/runner/test_proxy.py"""

import http.client
import json
import os
import queue
import secrets
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PROXY = Path(__file__).resolve().parent / "proxy.py"
KEY = "sk-ant-fake-" + secrets.token_hex(16)
TOKEN = "trial-" + secrets.token_hex(16)
MODEL, JUDGE = "claude-test-1", "claude-test-judge-1"
MARKER = "BODY-MARKER-7f3a"  # in every request body, so it shows if a body is logged
USAGE = {"input_tokens": 11, "cache_creation_input_tokens": 22, "cache_read_input_tokens": 33, "output_tokens": 44}  # 110
LOG_KEYS = {"status", "model", "reason", *USAGE}
# A proxy that obeyed these would send everything to a dead port.
ENV = {**os.environ, **dict.fromkeys(("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"), "http://127.0.0.1:9"),
       "no_proxy": "", "NO_PROXY": ""}


def msg(**extra):
    return {"model": MODEL, "max_tokens": 100, "messages": [{"role": "user", "content": MARKER}], **extra}


def user(*blocks):
    return msg(messages=[{"role": "user", "content": list(blocks)}])


def event(kind, **data):
    return f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n".encode()


START = event("message_start", message={"usage": {**USAGE, "output_tokens": 1}})
DELTA = event("message_delta", delta={}, usage={"output_tokens": 44})
FILLER = event("content_block_delta", index=0, delta={"type": "text_delta", "text": "x" * 40})
STOP = event("message_stop")


def answer(h, status=200, body=None, headers=()):
    data = json.dumps({"type": "message", "usage": USAGE} if body is None else body).encode()
    h.send_response(status)
    for name, value in (("content-type", "application/json"), ("content-length", str(len(data))), *headers):
        h.send_header(name, value)
    h.end_headers()
    h.wfile.write(data)


def sse(h, *chunks):
    h.send_response(200)
    h.send_header("content-type", "text/event-stream")
    h.end_headers()
    for chunk in chunks:
        h.wfile.write(chunk)
        h.wfile.flush()


def default_reply(h, body):
    if "count_tokens" in h.path:
        answer(h, body={"input_tokens": 7})
    elif json.loads(body).get("stream"):
        sse(h, START, DELTA, STOP)
    else:
        answer(h)


class Fake(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("content-length", 0)))
        headers = {k.lower(): v for k, v in self.headers.items()}
        self.server.seen.append((self.command, self.path, headers, body))
        self.server.reply(self, body)

    do_GET = do_PUT = do_DELETE = do_POST

    def log_message(self, *args):
        pass


class Upstream(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32


class ProxyTest(unittest.TestCase):
    def setUp(self):
        self.up = Upstream(("127.0.0.1", 0), Fake)
        self.up.seen, self.up.reply = [], default_reply
        threading.Thread(target=self.up.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(self.up.server_close)
        self.addCleanup(self.up.shutdown)
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(self.remove_dir)
        self.key_file = self.dir / "key"
        self.write_key(KEY + "\n")
        self.proc = None
        self.responses = []
        self.arrived = threading.Semaphore(0)
        self.release = threading.Event()
        self.addCleanup(self.release.set)

    def remove_dir(self):
        for path in self.dir.iterdir():
            path.unlink()
        self.dir.rmdir()

    def write_key(self, text, mode=0o600):
        self.key_file.unlink(missing_ok=True)
        self.key_file.write_text(text)
        self.key_file.chmod(mode)

    def command(self, **config):
        path = self.dir / "config.json"
        path.write_text(json.dumps({
            "listen_host": "127.0.0.1", "listen_port": 0, "upstream": f"http://127.0.0.1:{self.up.server_port}",
            "key_file": str(self.key_file), "token": TOKEN, "models": [MODEL, JUDGE],
            "max_requests": 100, "max_tokens": 100000, **config}))
        return [sys.executable, str(PROXY), str(path)]

    def start(self, **config):
        self.proc = subprocess.Popen(self.command(**config), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=ENV)
        lines, output = queue.Queue(), []

        def pump(pipe, is_stdout):
            with pipe:
                for line in pipe:
                    output.append(line)
                    if is_stdout:
                        lines.put(line)

        threads = [threading.Thread(target=pump, args=(pipe, pipe is self.proc.stdout), daemon=True)
                   for pipe in (self.proc.stdout, self.proc.stderr)]
        for thread in threads:
            thread.start()
        self.lines = lines
        self.addCleanup(self.stop, self.proc, threads, lines, output)
        try:
            self.port = json.loads(lines.get(timeout=5))["listening"]
        except queue.Empty:
            self.fail(f"no listening line: {b''.join(output)!r}")

    def stop(self, proc, threads, lines, output):
        """Stop one proxy, then check everything it printed and everything it answered."""
        proc.terminate()
        proc.wait(5)
        for thread in threads:
            thread.join(5)
        self.assertTrue(lines.empty(), "more than one log line for a request")
        printed = b"".join(output)
        for secret in (KEY, TOKEN, MARKER):
            self.assertNotIn(secret.encode(), printed)
        for response in self.responses:
            self.assertNotIn(KEY, repr(response))

    def line(self):
        try:
            entry = json.loads(self.lines.get(timeout=5))
        except queue.Empty:
            self.fail("no log line")
        self.assertLessEqual(set(entry), LOG_KEYS)
        return entry

    def send(self, body=None, path="/v1/messages", headers=None, method="POST"):
        """One request: (status, headers, body). The log line stays unread."""
        if self.proc is None:
            self.start()
        if headers is None:
            headers = {"x-api-key": TOKEN, "content-type": "application/json"}
        if not isinstance(body, bytes):
            body = json.dumps(msg() if body is None else body).encode()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body if method == "POST" else None, headers)
            r = conn.getresponse()
            response = r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
        finally:
            conn.close()
        self.responses.append(response)
        return response

    def post(self, *args, **kwargs):
        """send(), plus the request's log line."""
        response = self.send(*args, **kwargs)
        entry = self.line()
        self.assertEqual(entry["status"], response[0])
        return (*response, entry)

    def ok(self, *args, **kwargs):
        status, _, _, entry = self.post(*args, **kwargs)
        self.assertEqual(status, 200, entry)
        self.assertFalse(entry.get("reason"))
        return entry

    def refused(self, status, *args, **kwargs):
        forwarded = len(self.up.seen)
        got, _, _, entry = self.post(*args, **kwargs)
        self.assertIn(got, status if isinstance(status, tuple) else (status,), entry)
        self.assertTrue(entry.get("reason"), entry)
        self.assertEqual(len(self.up.seen), forwarded, "a refused request reached the upstream")

    def held(self, h, body):
        """Upstream reply that waits for self.release when the body says HOLD."""
        if b"HOLD" in body:
            self.arrived.release()
            self.release.wait(10)
        default_reply(h, body)

    # --- forwarding and refusals

    def test_forwards_with_the_real_key_and_only_three_headers(self):
        status, headers, data, entry = self.post(msg(), "/v1/messages?beta=true", {
            "x-api-key": TOKEN, "content-type": "application/json", "anthropic-version": "2023-06-01",
            "anthropic-beta": "some-beta", "user-agent": "trial-agent", "x-custom": "1", "cookie": "a=b",
            "accept-encoding": "gzip"})
        self.assertEqual(status, 200)
        self.assertEqual(headers["content-type"], "application/json")
        self.assertEqual(json.loads(data), {"type": "message", "usage": USAGE})
        self.assertEqual(entry, {**entry, "status": 200, "model": MODEL, **USAGE})
        self.assertFalse(entry.get("reason"))
        [(method, path, sent, body)] = self.up.seen
        self.assertEqual((method, path), ("POST", "/v1/messages?beta=true"))
        self.assertEqual(json.loads(body), msg())
        self.assertEqual(sent["x-api-key"], KEY)
        self.assertEqual(sent["content-type"], "application/json")
        self.assertEqual(sent["anthropic-version"], "2023-06-01")
        self.assertEqual(sent["anthropic-beta"], "some-beta")
        for name in ("authorization", "x-custom", "cookie"):
            self.assertNotIn(name, sent)
        self.assertNotEqual(sent.get("user-agent"), "trial-agent")
        self.assertNotIn("gzip", sent.get("accept-encoding", ""))
        self.assertNotIn(TOKEN, repr(sent))

    def test_token(self):
        for headers in ({}, {"x-api-key": "wrong"}, {"x-api-key": ""}, {"x-api-key": TOKEN[:-1]},
                        {"x-api-key": TOKEN + "x"}, {"x-api-key": KEY}, {"x-api-key": "t\xf6ken"},
                        {"authorization": "Bearer wrong"}, {"authorization": TOKEN}):
            with self.subTest(headers=headers):
                self.refused(401, headers=headers)
        self.ok(headers={"authorization": f"Bearer {TOKEN}"})
        self.assertNotIn("authorization", self.up.seen[-1][2])
        self.assertEqual(self.up.seen[-1][2]["x-api-key"], KEY)
        # Timing can't be tested reliably, so look for the call.
        self.assertIn("compare_digest", PROXY.read_text())

    def test_only_two_endpoints(self):
        for method, path in (("GET", "/v1/messages"), ("PUT", "/v1/messages"), ("DELETE", "/v1/messages"),
                             ("GET", "/v1/models"), ("POST", "/v1/models"), ("POST", "/v1/files"),
                             ("POST", "/v1/complete"), ("POST", "/v1/messages/batches"), ("POST", "/v1/messages/"),
                             ("POST", "/v1/messages?beta=false"), ("POST", "/v1/messages?foo=1"),
                             ("POST", "/v1/messages?beta=true&foo=1"), ("POST", "/v1/messages/count_tokens?foo=1")):
            with self.subTest(method=method, path=path):
                self.refused(404, path=path, method=method)
        paths = ["/v1/messages", "/v1/messages?beta=true",
                 "/v1/messages/count_tokens", "/v1/messages/count_tokens?beta=true"]
        for path in paths:
            self.ok(path=path)
        self.assertEqual([seen[1] for seen in self.up.seen], paths)

    def test_body_must_be_an_object_with_known_keys(self):
        for body in (b"", b"not json", b"[]", b'"x"', msg(mcp_servers=[]), msg(container="c"), msg(other=1)):
            for path in ("/v1/messages", "/v1/messages/count_tokens"):
                with self.subTest(body=body, path=path):
                    self.refused(400, body, path)

    def test_body_over_32_mib(self):
        self.start()
        # Only the header: the size must be refused without reading 32 MiB first.
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(conn.close)
        conn.putrequest("POST", "/v1/messages")
        conn.putheader("x-api-key", TOKEN)
        conn.putheader("content-length", str(32 * 1024 * 1024 + 1))
        conn.endheaders()
        status = conn.getresponse().status
        self.assertIn(status, (400, 413))
        self.assertEqual(self.line()["status"], status)
        self.assertEqual(self.up.seen, [])

    def test_every_allowed_key(self):
        body = msg(system="s", tools=[], tool_choice={"type": "auto"}, metadata={}, thinking={"type": "disabled"},
                   temperature=1, top_p=1, top_k=1, stream=False, stop_sequences=["x"], output_config={},
                   output_format={}, context_management={}, cache_control={"type": "ephemeral"})
        self.ok(body)
        self.assertEqual(json.loads(self.up.seen[0][3]), body)

    def test_models(self):
        no_model = msg()
        del no_model["model"]
        for body in (msg(model="claude-test-2"), msg(model=MODEL + "-x"), msg(model=MODEL[:-1]),
                     msg(model=[MODEL]), msg(model=None), no_model):
            for path in ("/v1/messages", "/v1/messages/count_tokens"):
                with self.subTest(body=body, path=path):
                    self.refused(403, body, path)
        self.assertEqual(self.ok(msg(model=JUDGE))["model"], JUDGE)

    def test_only_custom_tools(self):
        custom = {"name": "a", "input_schema": {"type": "object"}}
        for kind in ("web_search_20250305", "web_fetch_20250910", "code_execution_20250825", "bash_20250124",
                     "text_editor_20250728", "computer_20250124", "memory_20250818",
                     "tool_search_tool_regex_20251119", "mcp_toolset"):
            for path in ("/v1/messages", "/v1/messages/count_tokens"):
                with self.subTest(kind=kind, path=path):
                    self.refused(403, msg(tools=[custom, {"type": kind, "name": "t"}]), path)
        for tools in ("web_search", ["web_search"], {"type": "web_search_20250305"}):
            with self.subTest(tools=tools):
                self.refused((400, 403), msg(tools=tools))
        self.ok(msg(tools=[custom, {**custom, "type": "custom", "name": "b"}]))

    def test_url_and_file_sources(self):
        for source in ({"type": "url", "url": "https://example.com/x"}, {"type": "file", "file_id": "f"}, {}):
            image = {"type": "image", "source": source}
            nested = {"type": "document", "source": {"type": "content", "content": [image]}}
            for name, body in (
                    ("image", user(image)),
                    ("document", user({"type": "document", "source": source})),
                    ("system", msg(system=[image])),
                    ("assistant", msg(messages=[{"role": "assistant", "content": [image]}])),
                    ("tool_result", user({"type": "tool_result", "tool_use_id": "t", "content": [image]})),
                    ("document content", user(nested)),
                    ("all nested", user({"type": "tool_result", "tool_use_id": "t", "content": [nested]}))):
                for path in ("/v1/messages", "/v1/messages/count_tokens"):
                    with self.subTest(source=source, where=name, path=path):
                        self.refused(403, body, path)

    def test_inline_sources_and_tool_use_input_pass(self):
        image = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AA=="}}
        text = {"type": "document", "source": {"type": "text", "media_type": "text/plain", "data": "d"}}
        content = {"type": "document", "source": {"type": "content", "content": [image]}}
        url = {"source": {"type": "url", "url": "https://example.com"}}
        call = {"type": "tool_use", "id": "t", "name": "a", "input": {**url, "list": [url]}}
        body = msg(messages=[
            {"role": "user", "content": [image, text, content]},
            {"role": "assistant", "content": [call]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": [image, text]}]}])
        self.ok(body)
        self.assertEqual(json.loads(self.up.seen[0][3]), body)

    # --- what comes back

    def test_upstream_errors_pass_and_do_not_stop(self):
        error = {"type": "error", "error": {"type": "overloaded_error", "message": "busy"}}
        extra = (("retry-after", "7"), ("request-id", "req_fake"), ("set-cookie", "a=b"), ("x-extra", "1"))
        for code in (400, 429, 500, 529):
            self.up.reply = lambda h, body, code=code: answer(h, code, error, extra)
            status, headers, data, entry = self.post(msg(stream=code == 429))
            self.assertEqual((status, entry["model"]), (code, MODEL))
            self.assertEqual(json.loads(data), error)
            self.assertEqual(headers["content-type"], "application/json")
            self.assertEqual((headers["retry-after"], headers["request-id"]), ("7", "req_fake"))
            self.assertNotIn("set-cookie", headers)
            self.assertNotIn("x-extra", headers)
        self.up.reply = default_reply
        self.ok()

    def test_redirects_are_not_followed(self):
        location = f"http://127.0.0.1:{self.up.server_port}/elsewhere"
        self.up.reply = lambda h, body: answer(h, 307, {}, (("location", location),))
        status, headers, _, _ = self.post()
        self.assertEqual(status, 307)
        self.assertNotIn("location", headers)
        self.assertEqual(len(self.up.seen), 1)

    def test_echoed_key_is_replaced(self):
        echo = {"usage": USAGE, "text": f"before {KEY} after"}
        for code in (200, 400):
            self.up.reply = lambda h, body, code=code: answer(h, code, echo, (("request-id", KEY), ("retry-after", KEY)))
            status, headers, data, _ = self.post()
            self.assertEqual(status, code)
            text = json.loads(data)["text"]
            self.assertTrue(text.startswith("before ") and text.endswith(" after"), text)
            self.assertNotIn(KEY, text)
            self.assertNotIn(KEY, repr(headers))
        line = event("content_block_delta", delta={"text": f"before {KEY} after"})
        cut = line.index(KEY.encode()) + 10  # the key arrives in two writes
        self.up.reply = lambda h, body: sse(h, START, line[:cut], line[cut:], DELTA, STOP)
        status, _, data, entry = self.post(msg(stream=True))
        self.assertEqual(status, 200)
        self.assertNotIn(KEY.encode(), data)
        self.assertIn(b"before ", data)
        self.assertIn(b" after", data)
        self.assertTrue(data.endswith(DELTA + STOP))
        self.assertEqual(entry["output_tokens"], 44)

    def stream_and_wait(self, filler=0):
        def reply(h, body):
            sse(h, START)
            self.release.wait(10)
            for chunk in [FILLER] * filler + [DELTA, STOP]:
                h.wfile.write(chunk)

        self.up.reply = reply
        self.start()

    def test_streaming_arrives_before_the_upstream_finishes(self):
        self.stream_and_wait()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(conn.close)
        conn.request("POST", "/v1/messages", json.dumps(msg(stream=True)), {"x-api-key": TOKEN})
        r = conn.getresponse()
        self.assertEqual((r.status, r.headers["content-type"]), (200, "text/event-stream"))
        first = r.readline() + r.readline()  # times out if the proxy waits for the whole stream
        self.assertFalse(self.release.is_set())
        self.release.set()
        self.assertEqual(first + r.read(), START + DELTA + STOP)
        entry = self.line()
        self.assertEqual(entry, {**entry, "status": 200, "model": MODEL, **USAGE})

    def test_client_disconnect_still_records_usage(self):
        self.stream_and_wait(filler=5000)
        data = json.dumps(msg(stream=True)).encode()
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            sock.sendall(f"POST /v1/messages HTTP/1.1\r\nHost: x\r\nx-api-key: {TOKEN}\r\n"
                         f"content-length: {len(data)}\r\n\r\n".encode() + data)
            got = b""
            while b"message_start" not in got:
                chunk = sock.recv(4096)
                self.assertTrue(chunk, got)
                got += chunk
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))  # reset on close
        self.release.set()
        entry = self.line()
        self.assertEqual(entry, {**entry, "status": 200, "model": MODEL, **USAGE})

    # --- limits

    def test_max_requests(self):
        self.start(max_requests=2)
        self.refused(403, msg(model="claude-test-2"))  # refused requests don't count
        self.ok()
        self.ok(path="/v1/messages/count_tokens")
        self.refused(429)
        self.refused(429, path="/v1/messages/count_tokens")

    def test_max_tokens_counts_all_four_kinds(self):
        self.start(max_tokens=300)
        self.ok()  # used 110
        self.ok()  # used 220
        self.refused(429, msg(max_tokens=81))
        self.ok(msg(max_tokens=80))  # 220 + 80 does not pass 300
        self.refused(429, msg(max_tokens=1))

    def test_max_tokens_counts_streamed_usage(self):
        self.start(max_tokens=220)
        self.ok(msg(stream=True))  # used 110: message_delta's output_tokens replaces message_start's
        self.refused(429, msg(max_tokens=111))
        self.ok(msg(max_tokens=110))
        self.refused(429, msg(max_tokens=1))

    def test_requests_in_flight_reserve_max_tokens(self):
        self.up.reply = self.held
        self.start(max_tokens=300)
        with ThreadPoolExecutor() as pool:
            first = pool.submit(self.send, msg(max_tokens=200, system="HOLD"))
            try:
                self.assertTrue(self.arrived.acquire(timeout=5))
                self.refused(429, msg(max_tokens=101))
                self.ok(msg(max_tokens=100))
            finally:
                self.release.set()
            self.assertEqual(first.result()[0], 200)
        self.assertEqual(self.line()["status"], 200)
        self.ok(msg(max_tokens=80))  # used 220 and nothing reserved any more
        self.refused(429, msg(max_tokens=1))

    def test_upstream_error_frees_the_reservation(self):
        self.start(max_tokens=150)
        self.up.reply = lambda h, body: answer(h, 529, {"type": "error"})
        self.assertEqual(self.post(msg(max_tokens=150))[0], 529)
        self.up.reply = default_reply
        self.ok(msg(max_tokens=150))

    def test_count_tokens_reserves_nothing(self):
        self.up.reply = self.held
        self.start(max_tokens=150)
        with ThreadPoolExecutor() as pool:
            first = pool.submit(self.send, msg(max_tokens=150, system="HOLD"), "/v1/messages/count_tokens")
            try:
                self.assertTrue(self.arrived.acquire(timeout=5))
                self.ok(msg(max_tokens=150))
            finally:
                self.release.set()
            self.assertEqual(first.result()[0], 200)
        self.assertEqual(self.line()["status"], 200)

    def test_limits_hold_under_concurrency(self):
        self.up.reply = self.held
        for limit in ({"max_requests": 3}, {"max_tokens": 300}):
            with self.subTest(limit=limit):
                self.release.clear()
                self.up.seen.clear()
                self.start(**limit)
                with ThreadPoolExecutor(10) as pool:
                    jobs = [pool.submit(self.send, msg(system="HOLD")) for _ in range(10)]
                    try:
                        done = as_completed(jobs, timeout=4)
                        self.assertEqual([next(done).result()[0] for _ in range(7)], [429] * 7)
                    finally:
                        self.release.set()
                self.assertEqual(sorted(job.result()[0] for job in jobs), [200] * 3 + [429] * 7)
                self.assertEqual(sorted(self.line()["status"] for _ in jobs), [200] * 3 + [429] * 7)
                self.assertEqual(len(self.up.seen), 3)

    def test_missing_usage_stops_the_phase(self):
        for name, reply, body in (
                ("json", lambda h, body: answer(h, body={"type": "message"}), msg()),
                ("stream", lambda h, body: sse(h, event("message_start", message={}), STOP), msg(stream=True))):
            with self.subTest(name):
                self.up.reply = reply
                self.start()
                self.post(body)
                self.up.reply = default_reply
                self.refused(429)
                self.refused(429, path="/v1/messages/count_tokens")

    # --- key file

    def test_bad_key_file_refuses_to_start(self):
        for text, mode in (("", 0o600), ("\n", 0o600), (KEY, 0o640), (KEY, 0o604), (KEY, 0o644)):
            with self.subTest(empty=not text.strip(), mode=oct(mode)):
                self.write_key(text, mode)
                done = subprocess.run(self.command(), capture_output=True, timeout=5, env=ENV, check=False)
                self.assertNotEqual(done.returncode, 0)
                self.assertNotIn(b"listening", done.stdout)
                self.assertNotIn(KEY.encode(), done.stdout + done.stderr)

    def test_key_file_is_read_once(self):
        self.write_key(KEY, 0o400)
        self.start()
        self.write_key("sk-ant-fake-changed")
        self.ok()
        self.assertEqual(self.up.seen[0][2]["x-api-key"], KEY)


def setUpModule():
    if not PROXY.is_file():
        raise AssertionError(f"proxy.py is missing: {PROXY}")


if __name__ == "__main__":
    unittest.main()
