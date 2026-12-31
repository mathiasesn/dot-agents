#!/usr/bin/env python3
"""Model proxy for the isolated eval runner: python3 proxy.py <config.json>. It holds the real key."""

import hmac
import http.client
import json
import math
import os
import re
import signal
import stat
import sys
import threading
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

PATHS = {f"/v1/messages{end}{query}" for end in ("", "/count_tokens") for query in ("", "?beta=true")}
BODY_KEYS = set("model messages system tools tool_choice metadata max_tokens thinking temperature top_p top_k stream "
                "stop_sequences output_config output_format context_management cache_control".split())
BODY_LIMIT = 32 * 1024 * 1024
BLOCKS = ("text", "image", "document", "search_result", "thinking", "redacted_thinking", "tool_use", "tool_result",
          "tool_reference", "tool_addition", "tool_removal")
KINDS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
HIDDEN = "[redacted]"
TIMEOUT = 600  # seconds; slow model answers
IN_FLIGHT = 4  # billed requests at once per model: their input is counted only when they are answered


class Refused(Exception):
    def __init__(self, status, reason, retry_after=None):
        self.status, self.reason = status, reason
        # Without it, clients use up their quick retries while slow answers hold every slot.
        self.headers = {"retry-after": str(retry_after)} if retry_after else {}


def finite(text):
    number = float(text)  # also gets NaN and Infinity
    if not math.isfinite(number):
        raise ValueError("not a finite number")
    return number


def check_blocks(request):
    """Refuse blocks that are unknown, define a tool or point outside the request. tool_use input is not walked."""
    messages = request.get("messages", [])
    if not isinstance(messages, list) or not all(isinstance(message, dict) for message in messages):
        raise Refused(400, "messages is not a list of objects")
    todo = [request.get("system"), *(message.get("content") for message in messages)]
    while todo:
        item = todo.pop()
        if isinstance(item, list):
            todo += item
        elif isinstance(item, dict):
            kind = item.get("type")
            if kind not in BLOCKS:
                raise Refused(403, "content block type not allowed")
            if kind in ("tool_addition", "tool_removal"):
                tool = item.get("tool")
                if not isinstance(tool, dict) or tool.get("type") != "tool_reference":
                    raise Refused(403, "tools in messages are only allowed by reference")
            source = item.get("source")
            # The source of a search_result is only a label.
            if "source" in item and not (kind == "search_result" and isinstance(source, str)):
                if not isinstance(source, dict) or source.get("type") not in ("base64", "text", "content"):
                    raise Refused(403, "only inline sources are allowed")
                todo.append(source.get("content"))
            citations = item.get("citations")
            if isinstance(citations, list) and any(isinstance(cited, dict) and "url" in cited for cited in citations):
                raise Refused(403, "web citations are not allowed")
            todo.append(item.get("content"))


def check_edits(request):
    """Refuse compaction and unknown edits: the usage of a compaction is not in the counts that total() reads."""
    management = request.get("context_management", {})
    edits = management.get("edits", []) if isinstance(management, dict) else None
    if not isinstance(edits, list) or not all(isinstance(edit, dict) for edit in edits):
        raise Refused(400, "context_management is not an object with a list of edits")
    if not all(str(edit.get("type")).startswith("clear_") for edit in edits):
        raise Refused(403, "only clear_* context edits are allowed")


def total(*reports):
    """The four token counts of one answer, or None when its usage is missing or can't be trusted."""
    counts = {}
    for usage in reports:
        if not isinstance(usage, dict):
            return None
        for kind in KINDS:
            value = usage.get(kind)
            if value is None:
                continue
            if type(value) is not int or value < 0:
                return None
            counts[kind] = value
    if "input_tokens" in counts and "output_tokens" in counts:
        return {kind: counts.get(kind, 0) for kind in KINDS}
    return None


class Proxy(ThreadingHTTPServer):
    request_queue_size = 64

    def __init__(self, config):
        with open(config["key_file"], encoding="ascii") as file:
            if os.fstat(file.fileno()).st_mode & (stat.S_IRWXG | stat.S_IRWXO):
                sys.exit("error: the key file is open to group or others")
            self.key = file.read().strip()
        if not self.key:
            sys.exit("error: the key file is empty")
        url = urlsplit(config["upstream"])
        # http.client verifies certificates, follows no redirects and reads no proxy variables.
        self.connect = {"http": http.client.HTTPConnection, "https": http.client.HTTPSConnection}[url.scheme]
        self.upstream = url.netloc
        self.token = config["token"].encode()
        self.models = config["models"]
        self.max_requests, self.max_tokens = config["max_requests"], config["max_tokens"]
        self.forwarded = self.used = self.reserved = 0
        self.in_flight = Counter()  # per model, so an agent's open calls cannot block the judge
        self.stopped = False
        self.lock = threading.Lock()
        super().__init__((config["listen_host"], config["listen_port"]), Handler)

    def admit(self, model, reserve):
        with self.lock:
            if self.stopped:
                raise Refused(429, "stopped: an answer had no usage")
            if self.forwarded >= self.max_requests:
                raise Refused(429, "request limit")
            if self.used + reserve > self.max_tokens:
                raise Refused(429, "token limit")
            if self.used + self.reserved + reserve > self.max_tokens:
                raise Refused(429, "open requests hold the remaining tokens", retry_after=20)
            if reserve and self.in_flight[model] >= IN_FLIGHT:
                raise Refused(429, "too many requests at once", retry_after=20)
            self.forwarded += 1
            self.reserved += reserve
            self.in_flight[model] += reserve > 0

    def settle(self, model, reserve, spent, missing):
        with self.lock:
            self.reserved -= reserve
            self.in_flight[model] -= reserve > 0
            self.used += spent
            self.stopped = self.stopped or missing

    def log(self, status, model, usage=None, reason=None):
        entry = {"status": status, "model": model, **(usage or {})}
        if reason:
            entry["reason"] = reason
        with self.lock:
            print(json.dumps(entry), flush=True)

    def handle_error(self, request, client_address):
        # A traceback or message could quote a header.
        print(f"error: {sys.exc_info()[0].__name__}", file=sys.stderr, flush=True)


class Handler(BaseHTTPRequestHandler):
    # HTTP/1.0: one request per connection, and a stream ends when the connection closes.
    timeout = TIMEOUT
    gone = False  # the client stopped reading

    def __getattr__(self, name):
        if name.startswith("do_"):  # every method, so that all of them are refused and logged alike
            return self.serve
        raise AttributeError(name)

    def log_message(self, *args):
        pass

    def read_body(self):
        lengths = self.headers.get_all("content-length", [])
        if "transfer-encoding" in self.headers or len(lengths) != 1 or not re.fullmatch("[0-9]{1,12}", lengths[0].strip()):
            return Refused(400, "needs one Content-Length and no Transfer-Encoding")
        size = int(lengths[0])
        if size > BODY_LIMIT:
            return Refused(413, "body too large")
        body = self.rfile.read(size)
        return body if len(body) == size else Refused(400, "body cut short")

    def authorized(self):
        bearer = self.headers.get("authorization", "")
        given = (self.headers.get("x-api-key"), bearer[7:] if bearer.startswith("Bearer ") else None)
        return any(hmac.compare_digest(value.encode("latin-1", "replace"), self.server.token) for value in given if value)

    def serve(self):
        model = None
        try:
            # Read first: closing with unread bytes can reset the connection before the client sees the answer.
            body = self.read_body()
            if not self.authorized():
                raise Refused(401, "wrong or missing token")
            if self.command != "POST" or self.path not in PATHS:
                raise Refused(404, "unknown endpoint")
            if isinstance(body, Refused):
                raise body
            try:
                request = json.loads(body, parse_float=finite, parse_constant=finite)
                # The upstream gets exactly what was checked, also with duplicate keys.
                payload = json.dumps(request, separators=(",", ":")).encode()
            except (ValueError, RecursionError):
                raise Refused(400, "body is not JSON") from None
            if not isinstance(request, dict) or not BODY_KEYS.issuperset(request):
                raise Refused(400, "body is not an object with known keys")
            if request.get("model") not in self.server.models:
                raise Refused(403, "model not allowed")
            model = request["model"]
            tools = request.get("tools", [])
            if not isinstance(tools, list):
                raise Refused(400, "tools is not a list")
            if not all(isinstance(tool, dict) and tool.get("type", "custom") == "custom" for tool in tools):
                raise Refused(403, "only custom tools are allowed")
            check_blocks(request)
            check_edits(request)
            billed = "count_tokens" not in self.path
            reserve = request.get("max_tokens") if billed else 0
            if billed and (type(reserve) is not int or reserve < 1):
                raise Refused(400, "max_tokens is not a positive integer")
            self.server.admit(model, reserve)
        except Refused as refusal:
            self.server.log(refusal.status, model, reason=refusal.reason)
            self.fail(refusal.status, refusal.reason, refusal.headers)
            return
        self.forward(payload, model, reserve, billed)

    def forward(self, payload, model, reserve, billed):
        headers = {name: ", ".join(values) for name in ("content-type", "anthropic-version", "anthropic-beta")
                   if (values := self.headers.get_all(name))}
        connection = self.server.connect(self.server.upstream, timeout=TIMEOUT)
        status, data, streamed, back, start, deltas = None, None, False, {}, None, []
        sent = False
        try:
            connection.connect()
            sent = True
            connection.request("POST", self.path, payload, {**headers, "x-api-key": self.server.key})
            response = connection.getresponse()
            status = response.status
            back = {name: value.replace(self.server.key, HIDDEN)
                    for name in ("content-type", "retry-after", "request-id") if (value := response.headers.get(name))}
            if response.headers.get_content_type() == "text/event-stream":
                streamed = True
                self.head(status, back)
                # Read to the end even when the client has left, to record the usage.
                for line in iter(response.readline, b""):
                    if line.startswith(b"data:"):
                        try:
                            event = json.loads(line[5:])
                            if event["type"] == "message_start":
                                start = event["message"].get("usage")
                            elif event["type"] == "message_delta":
                                deltas.append(event.get("usage"))
                        except (ValueError, LookupError, TypeError, AttributeError, RecursionError):
                            pass  # an unreadable event leaves the usage incomplete
                    self.write(line.replace(self.server.key.encode(), HIDDEN.encode()))
            else:
                data = response.read()
        except (OSError, http.client.HTTPException, ValueError):
            pass  # not printed: the message could quote the key
        finally:
            connection.close()

        usage = None
        if billed and status == 200:
            if not streamed:
                try:
                    usage = total(json.loads(data)["usage"])
                except (ValueError, LookupError, TypeError, RecursionError):
                    pass
            # message_start has only a first output count; a message_delta has the final one.
            elif deltas and isinstance(deltas[-1], dict) and deltas[-1].get("output_tokens") is not None:
                usage = total(start, *deltas)
        # Settled and logged before the answer is complete, so the client's next request sees it.
        # A request without any answer may still be billed, so it costs what it reserved.
        spent = sum(usage.values()) if usage else reserve if sent and status is None else 0
        self.server.settle(model, reserve, spent, missing=billed and status == 200 and not usage)
        if streamed:
            self.server.log(status, model, usage)
        elif data is None:
            self.server.log(502, model, reason=f"no answer: counted {spent} tokens" if spent else None)
            self.fail(502, "upstream connection failed")
        else:
            self.server.log(status, model, usage)
            data = data.replace(self.server.key.encode(), HIDDEN.encode())
            self.head(status, {**back, "content-length": str(len(data))})
            self.write(data)

    def head(self, status, headers):
        try:
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
        except OSError:
            self.gone = True

    def write(self, data):
        if not self.gone:
            try:
                self.wfile.write(data)
            except OSError:
                self.gone = True

    def fail(self, status, reason, headers=None):
        data = json.dumps({"type": "error", "error": {"type": "proxy_error", "message": reason}}).encode()
        self.head(status, {**(headers or {}), "content-type": "application/json", "content-length": str(len(data))})
        self.write(data)


def main():
    # PID 1 in its container ignores signals without a handler. Every log line is already flushed.
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: os._exit(0))
    with open(sys.argv[1], encoding="utf-8") as file:
        server = Proxy(json.load(file))
    print(json.dumps({"listening": server.server_port}), flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
