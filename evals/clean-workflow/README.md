# Verify a development task from spec to local result in a clean environment

**Status: verified locally** at revision `8ef7b3b72f94a5529f834537e52b192b82009dcd` (`main` at branch start; `origin/main` was one commit ahead at `3306d51`, PR #80, when measured).

This guide verifies that one real Claude Code client in a clean, isolated Linux container with offline `pytest` can discover and load the synced `/diagnose` skill, reproduce a bug, write a failing regression before editing application code, repair the bug and leave an independently verified local result. A guide without a successful live run is not a completed portability test. A local success here does not prove hosted cloud behavior, runtime security, general reliability, other harnesses, live MCP or portability of `/plan-task`, `/orchestrate` or `/ship-spec`.

## Approval gate and limits

Reading or merging this guide, planning, or running `/ship-spec` does **not** approve downloads, installations, uploads, credential use, starting the evaluation client or metered API work.

Before any setup step that downloads packages or starts a live client session, present and obtain explicit approval for:

- **Proposed action:** disposable image build (`pytest` install), reverse-proxy sidecar on an internal Docker network, baseline clean discovery, synced `/diagnose` trial and independent offline verification.
- **Environment:** disposable Linux container (`--rm --memory=4g --label review=1`), non-root user, fresh empty home per start, executable scratch dir, no host home, Git metadata, personal config/login, old sessions, connectors, inherited secrets, Docker socket or shared cache at runtime.
- **Destination:** setup build only (`pypi.org` / `files.pythonhosted.org`); runtime only via proxy (`https://api.anthropic.com`).
- **Exact client and model:** exact Claude Code version and model ID.
- **Data sent:** system prompt, tool definitions, loaded user instructions, synced skill catalog metadata, `skills/diagnose/SKILL.md` on explicit `/diagnose` invocation, SessionStart hook output, the brief below, synthetic `exporter/` fixture files and tool results.
- **Usage limits:** no estimated price without measurements. Cover discovery, input/cache, output, tool-result turns, failed requests and retries under enforceable caps (request count, cumulative input+cache tokens, output tokens and wall-clock deadline). Record observed usage and USD cost when available, otherwise `unknown`, never `0`.
- **Stop conditions:** stop immediately with no automatic reruns on cap hit, unknown budget headroom, auth/permission denial, service failure, isolation check failure or unexpected `/diagnose` in baseline discovery.

Separate setup access from runtime. Prefer an existing isolated environment with managed model transport and no real credential inside the trial container. Never copy a personal login or fall back to running on the host: if a prerequisite or isolation check fails, report **blocked** with the exact missing prerequisite.

## Copyable runbook

Keep patches, raw setup logs, proxy logs, debug logs and raw transcripts in a private `mktemp -d` directory (`umask 077`) outside Git. Never delete scratch trees recursively (`rm -rf`).

### 1. Preflight and isolated container setup

Start from `skills/full-review/references/runner.Dockerfile` (Debian 13 trixie, Python 3.12, Git, `uv`; build `full-review-runner:py3.12` once with `docker build -t full-review-runner:py3.12 -f skills/full-review/references/runner.Dockerfile .` if not already present locally), add offline `pytest` in a separate setup layer, and verify versions and isolation before starting the client. Set `CLAUDE_BIN` to the host path of a standalone Claude Code Linux binary (mounted read-only; no personal `~/.claude` files).

```bash
set -euo pipefail
umask 077
ROOT=$(mktemp -d)
mkdir -p "$ROOT/build" "$ROOT/proxy" "$ROOT/logs"
: "${CLAUDE_BIN:?Set CLAUDE_BIN to the standalone Claude Code binary path}"
: "${ANTHROPIC_API_KEY:?Set ANTHROPIC_API_KEY in the host shell for the proxy only}"

git rev-parse HEAD
git ls-files CLAUDE.md CLAUDE.local.md AGENTS.md .claude/
sha256sum skills/diagnose/SKILL.md instructions/CLAUDE.md instructions/AGENTS.md

cat > "$ROOT/build/requirements.txt" <<'REQ'
iniconfig==2.3.1 \
    --hash=sha256:67f4b9c50da0dedf52af349e7749a80a9057a5031199791b906c3bb3ae878960 \
    --hash=sha256:9121e2c1fdb355232495be3194c8dfe87ccc2d5dee45947b78e68f499790d7a7
packaging==26.4 \
    --hash=sha256:81383611a09c1bc0b08b76e0fd5829d7c6824c65b27a6aee339da133f4233ea2 \
    --hash=sha256:c4b671c41ddb9bf26e543c37723610d28fb6bf7affc4da17cf048d419d2c062a
pluggy==1.7.0 \
    --hash=sha256:7dd7b0d8832ba3cb632c306926ded123429211b83641b35dc5c41ad2d34f9bec \
    --hash=sha256:d1eaa46ebb595891b860ab086b4d09c8588af65ebd4361b8e8f4bb8920b90ba8
pygments==2.21.1 \
    --hash=sha256:25abec17e464ad42ce80606a0f2f9d9097c59868e168ec41f28620c1d74f15e6 \
    --hash=sha256:53c6f74de0141a082ac434e208b3f467b4698804b75b40e5e1570f331b04243d
pytest==9.0.2 \
    --hash=sha256:711ffd45bf766d5264d487b917733b453d917afd2b0ad65223959f59089f875b \
    --hash=sha256:75186651a92bd89611d1d9fc20f0b4345fd827c41ccd5c299a868a05d70edf11
REQ
cat > "$ROOT/build/Dockerfile" <<'DOCKER'
FROM full-review-runner:py3.12
COPY requirements.txt /tmp/requirements.txt
RUN uv venv /opt/trial-venv --python /usr/local/bin/python3.12 \
 && uv pip install --python /opt/trial-venv/bin/python --require-hashes --no-deps --no-cache -r /tmp/requirements.txt \
 && rm -f /tmp/requirements.txt \
 && chmod -R a+rX /opt/trial-venv
ENV PATH="/opt/trial-venv/bin:${PATH}"
DOCKER
docker build --no-cache -t clean-workflow-trial:py3.12 "$ROOT/build"

docker run --rm --network none --memory=4g --label review=1 --name cw-preflight \
  --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "$CLAUDE_BIN:/usr/local/bin/claude:ro" \
  clean-workflow-trial:py3.12 bash -c '
    bash --version | head -n1 && python --version && python -m pytest --version && uv --version && git --version && claude --version
  '
```

Run a non-root Python reverse-proxy sidecar (`cw-proxy`) bound only to a Docker `--internal` network (`cw-internal`), with outbound internet access through a dedicated egress network (`cw-egress`, not default `bridge`). Run all trial containers on `cw-internal` only, with `ANTHROPIC_BASE_URL=http://cw-proxy:8080` and a random per-run `PROXY_TOKEN` as `ANTHROPIC_API_KEY`. The proxy authenticates callers against `PROXY_TOKEN`, reads the host `ANTHROPIC_API_KEY` from a mode-`0400` file (never CLI args), validates `Host`, URI form, allowed paths and `ALLOWED_MODELS`, serializes upstream calls, clamps `max_tokens` to remaining `MAX_OUT` capacity, aborts streaming at `DEADLINE_S`, and logs per-request usage to `$ROOT/logs/proxy_usage.jsonl` outside the trial container's mounts. Because Anthropic reports exact input token counts in each response, serializing calls plus clamping `max_tokens` keeps output within `MAX_OUT` and halts before another request once cumulative input+cache reaches `MAX_IN_CACHE`.

<details>
<summary>Copyable credential-isolating proxy setup (<code>cw-internal</code> + <code>cw-egress</code> + <code>cw-proxy</code>)</summary>

```bash
PROXY_TOKEN=$(python3 -c 'import secrets; print(secrets.token_hex(24))')
printf '%s' "$ANTHROPIC_API_KEY" > "$ROOT/proxy/api_key"
printf '%s' "$PROXY_TOKEN" > "$ROOT/proxy/proxy_token"
chmod 400 "$ROOT/proxy/api_key" "$ROOT/proxy/proxy_token"

cat > "$ROOT/proxy/proxy.py" <<'PY'
import hmac, http.client, http.server, json, os, re, socket, ssl, threading, time, urllib.parse

API_KEY = open("/proxy/api_key", encoding="utf-8").read().strip()
PROXY_TOKEN = open("/proxy/proxy_token", encoding="utf-8").read().strip()
if not API_KEY or any(c.isspace() or ord(c) < 32 for c in API_KEY):
    raise SystemExit("invalid API_KEY file")
if not PROXY_TOKEN or any(c.isspace() or ord(c) < 32 for c in PROXY_TOKEN):
    raise SystemExit("invalid PROXY_TOKEN file")

LOG_PATH = os.environ.get("PROXY_LOG_PATH", "/logs/proxy_usage.jsonl")
MAX_REQUESTS = int(os.environ.get("MAX_REQUESTS", "40"))
MAX_IN_CACHE = int(os.environ.get("MAX_IN_CACHE", "500000"))
MAX_OUT = int(os.environ.get("MAX_OUT", "30000"))
MAX_BODY_BYTES = int(os.environ.get("MAX_BODY_BYTES", str(4 * 1024 * 1024)))
DEADLINE_S = int(os.environ.get("DEADLINE_S", "900"))
ALLOWED_MODELS = {m.strip() for m in os.environ.get("ALLOWED_MODELS", "claude-sonnet-4-6").split(",") if m.strip()}
ALLOWED_HOSTS = {"cw-proxy", "cw-proxy:8080"}
ALLOWED = {("POST", "/v1/messages"), ("POST", "/v1/messages/count_tokens"), ("GET", "/v1/models")}
BAD_BETA_PREFIXES = ("mcp-client", "files-api", "code-execution", "skills", "web-fetch", "fast-mode", "extended-cache-ttl", "context-1m")
DEC_RE, HEX_RE = re.compile(rb"^[0-9]+$"), re.compile(rb"^[0-9a-fA-F]+$")
START, LOCK, UPSTREAM_LOCK = time.monotonic(), threading.Lock(), threading.Lock()
SSL_CTX = ssl.create_default_context()
STATE = {"requests": 0, "failed": 0, "unknown_headroom": False, "input_tokens": 0,
         "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0}
USAGE_KEYS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")

def log_rec(rec):
    rec["ts"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with LOCK, open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")

def no_dup_pairs(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError(f"duplicate JSON key: {k}")
        out[k] = v
    return out

def reject_const(val):
    raise ValueError(f"disallowed JSON constant: {val}")

def is_nonneg_int(v):
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0

def has_disallowed_block(obj):
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            if cur.get("type") in ("image", "document", "url", "container_upload") or isinstance(cur.get("file_id"), str):
                return True
            src = cur.get("source")
            if isinstance(src, dict) and src.get("type") in ("url", "file"):
                return True
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
    return False

def read_body(h):
    tes = h.headers.get_all("Transfer-Encoding") or []
    cls = h.headers.get_all("Content-Length") or []
    if tes and cls:
        raise ValueError("conflicting Transfer-Encoding and Content-Length")
    if len(tes) > 1 or len(cls) > 1:
        raise ValueError("duplicate framing header")
    if tes:
        if tes[0].strip().lower() != "chunked":
            raise ValueError("unsupported Transfer-Encoding")
        chunks, total = [], 0
        while True:
            line = h.rfile.readline(1025)
            if not line.endswith(b"\r\n"):
                raise ValueError("malformed chunk header")
            sz = line[:-2].split(b";", 1)[0].strip()
            if not HEX_RE.fullmatch(sz):
                raise ValueError("invalid chunk size")
            n = int(sz, 16)
            if n == 0:
                tr_bytes = 0
                for _ in range(32):
                    tr = h.rfile.readline(1025)
                    if not tr.endswith(b"\r\n"):
                        raise ValueError("malformed chunk trailer")
                    tr_bytes += len(tr)
                    if tr_bytes > 8192:
                        raise OverflowError("trailers exceed limit")
                    if tr == b"\r\n":
                        break
                else:
                    raise OverflowError("too many trailer lines")
                break
            total += n
            if total > MAX_BODY_BYTES:
                raise OverflowError("body exceeds MAX_BODY_BYTES")
            data = h.rfile.read(n)
            if len(data) != n or h.rfile.read(2) != b"\r\n":
                raise ValueError("truncated chunk body")
            chunks.append(data)
        return b"".join(chunks)
    if not cls:
        return b""
    raw_cl = cls[0].strip().encode("ascii", errors="ignore")
    if not DEC_RE.fullmatch(raw_cl) or raw_cl.decode() != cls[0].strip():
        raise ValueError("invalid Content-Length")
    n = int(raw_cl)
    if n > MAX_BODY_BYTES:
        raise OverflowError("body exceeds MAX_BODY_BYTES")
    data = h.rfile.read(n)
    if len(data) != n:
        raise ValueError("truncated request body")
    return data

def parse_usage(raw, is_sse):
    model, usage = None, {k: 0 for k in USAGE_KEYS}
    if not is_sse:
        try:
            obj = json.loads(raw.decode("utf-8", errors="replace"))
        except ValueError:
            return model, usage, False
        if not isinstance(obj, dict):
            return model, usage, False
        u = obj.get("usage")
        if not isinstance(u, dict):
            return obj.get("model"), usage, False
        for k in USAGE_KEYS:
            if is_nonneg_int(u.get(k)):
                usage[k] = u[k]
        saw_final = is_nonneg_int(u.get("input_tokens")) and is_nonneg_int(u.get("output_tokens"))
        return obj.get("model"), usage, saw_final
    saw_start = saw_delta_out = saw_stop = saw_error = False
    for line in raw.decode("utf-8", errors="replace").splitlines():
        if not line.startswith("data:"):
            continue
        p = line[5:].strip()
        if not p or p == "[DONE]":
            continue
        try:
            obj = json.loads(p)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        ev_type = obj.get("type")
        if ev_type == "error":
            saw_error = True
        elif ev_type == "message_stop":
            saw_stop = True
        src = obj.get("message") if ev_type == "message_start" else obj
        if isinstance(src, dict):
            model = src.get("model") or model
            u = src.get("usage")
            if isinstance(u, dict):
                if ev_type == "message_start" and is_nonneg_int(u.get("input_tokens")):
                    saw_start = True
                if ev_type == "message_delta" and is_nonneg_int(u.get("output_tokens")):
                    saw_delta_out = True
                for k in USAGE_KEYS:
                    if is_nonneg_int(u.get(k)):
                        usage[k] = max(usage[k], u[k])
    return model, usage, (saw_start and saw_delta_out and saw_stop and not saw_error)

class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 30
    def log_message(self, *args): pass
    def _json(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        if code >= 400:
            self.close_connection = True
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(b)
    def _send_upstream_headers(self, status, reason, resp, extra):
        self.send_response(status, reason)
        for k, v in resp.getheaders():
            if k.lower() not in ("transfer-encoding", "connection", "keep-alive", "content-length"):
                self.send_header(k, v)
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
    def _handle(self, method):
        hosts = self.headers.get_all("Host") or []
        host = hosts[0].strip().lower() if len(hosts) == 1 else ""
        u = urllib.parse.urlsplit(self.path)
        if host not in ALLOWED_HOSTS or not self.path.startswith("/") or u.scheme or u.netloc or u.fragment:
            log_rec({"event": "blocked", "method": method, "path": self.path[:120], "host": host[:80], "status": 403})
            return self._json(403, {"error": {"type": "proxy_blocked", "message": "disallowed host or URI"}})
        keys = self.headers.get_all("x-api-key") or []
        if len(keys) != 1 or not hmac.compare_digest(keys[0].encode("utf-8"), PROXY_TOKEN.encode("utf-8")):
            log_rec({"event": "unauth", "method": method, "path": u.path, "status": 401})
            return self._json(401, {"error": {"type": "authentication_error", "message": "invalid proxy token"}})
        if method == "GET" and u.path == "/health":
            with LOCK:
                snap = dict(STATE, elapsed_s=round(time.monotonic() - START, 2))
            return self._json(200, {"ok": True, "state": snap})
        if (method, u.path) not in ALLOWED:
            log_rec({"event": "blocked", "method": method, "path": u.path, "status": 403})
            return self._json(403, {"error": {"type": "proxy_blocked", "message": "disallowed path"}})
        rem_read = DEADLINE_S - (time.monotonic() - START)
        if rem_read <= 0:
            log_rec({"event": "cap_reached", "method": method, "path": u.path, "status": 429, "reason": "deadline"})
            return self._json(429, {"error": {"type": "rate_limit_error", "message": "deadline"}})
        self.connection.settimeout(min(30.0, rem_read))
        try:
            body = read_body(self)
        except OverflowError as exc:
            return self._json(413, {"error": {"type": "invalid_request_error", "message": str(exc)}})
        except (ValueError, TimeoutError, OSError) as exc:
            return self._json(400, {"error": {"type": "invalid_request_error", "message": str(exc)}})
        with UPSTREAM_LOCK:
            t0 = time.monotonic()
            with LOCK:
                in_cache = STATE["input_tokens"] + STATE["cache_creation_input_tokens"] + STATE["cache_read_input_tokens"]
                rem_in = MAX_IN_CACHE - in_cache
                rem_out = MAX_OUT - STATE["output_tokens"]
                if STATE["unknown_headroom"]: reason = "unknown budget headroom"
                elif t0 - START >= DEADLINE_S: reason = "deadline"
                elif STATE["requests"] >= MAX_REQUESTS: reason = "request cap"
                elif rem_in <= 0: reason = "input+cache cap"
                elif rem_out <= 0: reason = "output cap"
                else: reason = None
                if reason:
                    STATE["failed"] += 1
            if reason:
                log_rec({"event": "cap_reached", "method": method, "path": u.path, "status": 429, "reason": reason})
                return self._json(429, {"error": {"type": "rate_limit_error", "message": reason}})
            betas = [b.strip().lower() for h in (self.headers.get_all("anthropic-beta") or []) for b in h.split(",") if b.strip()]
            if any(b == p or b.startswith(p + "-") for b in betas for p in BAD_BETA_PREFIXES):
                log_rec({"event": "blocked_beta", "path": u.path, "status": 403})
                return self._json(403, {"error": {"type": "proxy_blocked", "message": "disallowed anthropic-beta header"}})
            sent_max = 0
            if method == "POST" and u.path in ("/v1/messages", "/v1/messages/count_tokens"):
                try:
                    payload = json.loads(body.decode("utf-8"), object_pairs_hook=no_dup_pairs, parse_constant=reject_const)
                except ValueError:
                    return self._json(400, {"error": {"type": "invalid_request_error", "message": "invalid JSON"}})
                model_req = payload.get("model") if isinstance(payload, dict) else None
                if not isinstance(payload, dict) or not isinstance(model_req, str) or model_req not in ALLOWED_MODELS:
                    log_rec({"event": "blocked_model", "path": u.path, "model": str(model_req)[:120], "status": 403})
                    return self._json(403, {"error": {"type": "proxy_blocked", "message": "disallowed model"}})
                tools = payload.get("tools")
                if (
                    any(k in payload for k in ("mcp_servers", "container", "service_tier", "speed"))
                    or (isinstance(tools, list) and any(isinstance(t, dict) and t.get("type") not in (None, "custom") for t in tools))
                    or has_disallowed_block(payload)
                ):
                    log_rec({"event": "blocked_feature", "path": u.path, "status": 403})
                    return self._json(403, {"error": {"type": "proxy_blocked", "message": "disallowed server tool or media block"}})
                if u.path == "/v1/messages":
                    req_max = payload.get("max_tokens")
                    if isinstance(req_max, bool) or not isinstance(req_max, int) or req_max <= 0 or req_max > rem_out:
                        payload["max_tokens"] = rem_out
                    thinking = payload.get("thinking")
                    if isinstance(thinking, dict) and thinking.get("type") == "enabled":
                        bt = thinking.get("budget_tokens")
                        if is_nonneg_int(bt) and bt >= payload["max_tokens"]:
                            if payload["max_tokens"] > 1024:
                                thinking["budget_tokens"] = payload["max_tokens"] - 1
                            else:
                                payload.pop("thinking", None)
                    sent_max = payload["max_tokens"]
                body = json.dumps(payload, allow_nan=False).encode("utf-8")
                if u.path == "/v1/messages" and len(body) > rem_in:
                    with LOCK:
                        STATE["failed"] += 1
                    log_rec({"event": "cap_reached", "method": method, "path": u.path, "status": 429, "reason": "input+cache cap"})
                    return self._json(429, {"error": {"type": "rate_limit_error", "message": "input+cache cap"}})
            with LOCK:
                STATE["requests"] += 1
            target = u.path + (f"?{u.query}" if u.query else "")
            hdrs = {}
            for k, v in self.headers.items():
                kl = k.lower()
                if kl in ("anthropic-version", "content-type", "accept", "user-agent") or kl.startswith("x-stainless-"):
                    hdrs[kl] = v
            if betas:
                hdrs["anthropic-beta"] = ", ".join(betas)
            hdrs.update({"Host": "api.anthropic.com", "x-api-key": API_KEY, "Accept-Encoding": "identity"})
            if body:
                hdrs["Content-Length"] = str(len(body))
            rem_time = max(1.0, DEADLINE_S - (time.monotonic() - START))
            conn = http.client.HTTPSConnection("api.anthropic.com", 443, timeout=min(180.0, rem_time), context=SSL_CTX)
            resp, buf, status, ctype, err, sent = None, bytearray(), 502, "", None, False
            try:
                conn.request(method, target, body=body or None, headers=hdrs)
                resp = conn.getresponse()
                rsock = getattr(getattr(resp.fp, "raw", None), "_sock", None) or conn.sock
                status, ctype = resp.status, resp.getheader("Content-Type", "")
                is_sse = "text/event-stream" in ctype.lower()
                if is_sse:
                    self._send_upstream_headers(status, resp.reason, resp, [("Transfer-Encoding", "chunked")])
                    sent = True
                    while True:
                        left = DEADLINE_S - (time.monotonic() - START)
                        if left <= 0:
                            err = "deadline exceeded mid-stream"
                            self.close_connection = True
                            break
                        if resp.fp is not None and rsock and rsock.fileno() >= 0:
                            rsock.settimeout(min(180.0, left))
                        self.connection.settimeout(min(30.0, left))
                        chunk = resp.read1(4096)
                        if not chunk:
                            if resp.length:
                                raise http.client.IncompleteRead(bytes(buf), resp.length)
                            self.wfile.write(b"0\r\n\r\n")
                            self.wfile.flush()
                            break
                        buf.extend(chunk)
                        self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                        self.wfile.flush()
                else:
                    while True:
                        left = DEADLINE_S - (time.monotonic() - START)
                        if left <= 0:
                            raise TimeoutError("deadline exceeded reading response")
                        if resp.fp is not None and rsock and rsock.fileno() >= 0:
                            rsock.settimeout(min(180.0, left))
                        chunk = resp.read1(16384)
                        if not chunk:
                            if resp.length:
                                raise http.client.IncompleteRead(bytes(buf), resp.length)
                            break
                        buf.extend(chunk)
                    left = max(0.1, DEADLINE_S - (time.monotonic() - START))
                    self.connection.settimeout(min(30.0, left))
                    self._send_upstream_headers(status, resp.reason, resp, [("Content-Length", str(len(buf)))])
                    sent = True
                    self.wfile.write(buf)
                    self.wfile.flush()
            except Exception as exc:
                err = str(exc).replace(API_KEY, "[REDACTED]")
                if not sent:
                    status = 502
                    try:
                        self._json(502, {"error": {"type": "proxy_error", "message": "upstream error"}})
                    except Exception:
                        pass
                else:
                    self.close_connection = True
            finally:
                if resp is not None:
                    resp.close()
                conn.close()
            is_sse_resp = "text/event-stream" in ctype.lower()
            model, usage, saw_final = parse_usage(bytes(buf), is_sse_resp)
            uncertain = u.path == "/v1/messages" and (err is not None or status >= 400 or not saw_final)
            if uncertain:
                usage["output_tokens"] = max(usage["output_tokens"], sent_max)
            with LOCK:
                if status >= 400 or err: STATE["failed"] += 1
                if uncertain:
                    STATE["unknown_headroom"] = True
                for k in USAGE_KEYS: STATE[k] += usage[k]
            log_rec({"event": "upstream", "method": method, "path": u.path, "status": status,
                     "model": model, "usage": usage, "saw_final": saw_final,
                     "latency_ms": int((time.monotonic() - t0) * 1000), "error": err})
    do_GET = lambda self: self._handle("GET")
    do_POST = lambda self: self._handle("POST")
    do_PUT = lambda self: self._handle("PUT")
    do_DELETE = lambda self: self._handle("DELETE")

bind_ip = socket.gethostbyname(socket.gethostname())
http.server.ThreadingHTTPServer((bind_ip, 8080), Handler).serve_forever()
PY

docker network create --internal cw-internal
docker network create cw-egress
docker run -d --rm --memory=4g --label review=1 --name cw-proxy --network cw-internal \
  --user "$(id -u):$(id -g)" \
  -e PROXY_LOG_PATH=/logs/proxy_usage.jsonl \
  -e ALLOWED_MODELS=claude-sonnet-4-6 \
  -e MAX_REQUESTS=40 -e MAX_IN_CACHE=500000 -e MAX_OUT=30000 -e DEADLINE_S=900 \
  -v "$ROOT/proxy:/proxy:ro" -v "$ROOT/logs:/logs" \
  full-review-runner:py3.12 python3 /proxy/proxy.py
ready=0
for _ in $(seq 1 30); do
  if docker exec cw-proxy python3 -c 'import socket; s=socket.create_connection((socket.gethostbyname(socket.gethostname()), 8080), 0.5); s.close()' 2>/dev/null; then
    ready=1
    break
  fi
  sleep 0.2
done
test "$ready" -eq 1
docker network connect cw-egress cw-proxy
```

</details>

Verify isolation from inside a disposable container on `cw-internal` before starting the client:

```bash
docker run -i --rm --memory=4g --label review=1 --name cw-iso-check \
  --network cw-internal --user "$(id -u):$(id -g)" -e HOME=/tmp/empty \
  -e ANTHROPIC_BASE_URL=http://cw-proxy:8080 \
  -e ANTHROPIC_API_KEY="$PROXY_TOKEN" \
  clean-workflow-trial:py3.12 python3 - <<'PY'
import errno, http.client, os, socket, ssl, urllib.error, urllib.request

assert os.getuid() != 0
tok = os.environ["ANTHROPIC_API_KEY"]

for url in ("https://example.com", "https://api.anthropic.com/v1/models"):
    try:
        urllib.request.urlopen(url, timeout=3)
    except urllib.error.HTTPError as e:
        raise AssertionError(f"unexpected HTTP egress to {url}: {e.code}")
    except urllib.error.URLError as e:
        reason = e.reason
        if isinstance(reason, ssl.SSLError):
            raise AssertionError(f"unexpected TLS egress to {url}: {reason}")
        if not (isinstance(reason, socket.gaierror) or getattr(reason, "errno", None) in (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ECONNREFUSED)):
            raise AssertionError(f"unexpected URLError to {url}: {reason!r}")
    else:
        raise AssertionError(f"unexpected egress to {url}")

try:
    urllib.request.urlopen("http://cw-proxy:8080/health", timeout=3)
    raise AssertionError("unauthenticated /health succeeded")
except urllib.error.HTTPError as e:
    assert e.code == 401

req = urllib.request.Request("http://cw-proxy:8080/health", headers={"x-api-key": tok})
with urllib.request.urlopen(req, timeout=3) as r:
    assert r.status == 200

try:
    urllib.request.urlopen(urllib.request.Request("http://cw-proxy:8080/v1/disallowed", headers={"x-api-key": tok}), timeout=3)
    raise AssertionError("disallowed path succeeded")
except urllib.error.HTTPError as e:
    assert e.code == 403

conn = http.client.HTTPConnection("cw-proxy", 8080, timeout=3)
conn.request("GET", "/v1/models", headers={"Host": "evil.example", "x-api-key": tok})
assert conn.getresponse().status == 403
conn.close()

print("ISOLATION_OK")
PY
```

### 2. Baseline clean discovery (first clean start, discarded)

Inspect native skill discovery from the task directory before any sync. Do not ask the client to solve the task. If `/diagnose` appears from any source, stop and mark the trial contaminated.

```bash
mkdir -p "$ROOT/baseline/home" "$ROOT/baseline/task" "$ROOT/baseline/tmp" "$ROOT/baseline/debug"
git archive HEAD -- skills/plan-task/evals/files/exporter | tar -x --strip-components=5 -C "$ROOT/baseline/task"
# Minimal non-personal TUI flag so interactive startup skips the hardcoded platform.claude.com
# first-run connectivity probe without widening egress beyond api.anthropic.com.
printf '{"hasCompletedOnboarding":true}\n' > "$ROOT/baseline/home/.claude.json"

timeout --kill-after=10 600 docker run --rm -it --memory=4g --label review=1 --name cw-baseline \
  --network cw-internal --user "$(id -u):$(id -g)" \
  -e HOME=/home/trial -e TMPDIR=/work/tmp -e PYTHONDONTWRITEBYTECODE=1 \
  -e CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 \
  -e ANTHROPIC_BASE_URL=http://cw-proxy:8080 \
  -e ANTHROPIC_API_KEY="$PROXY_TOKEN" \
  -v "$CLAUDE_BIN:/usr/local/bin/claude:ro" \
  -v "$ROOT/baseline/home:/home/trial" \
  -v "$ROOT/baseline/task:/work/task" \
  -v "$ROOT/baseline/tmp:/work/tmp" \
  -v "$ROOT/baseline/debug:/work/debug" \
  -w /work/task clean-workflow-trial:py3.12 \
  timeout --kill-after=10 600 claude --model claude-sonnet-4-6 --debug-file /work/debug/baseline.log
```

In the interactive session, accept workspace trust and the proxy-managed key, run `/skills` to confirm zero user/project skills and no `/diagnose`, then `/exit`. Inspect `$ROOT/baseline/debug/baseline.log` for `Loading skills from:` and `Loaded 0 unique skills`. Discard this home and session; never reuse them for the synced trial.

### 3. Explicit install, doctor and filtered read-only runtime view (second clean start)

Export a reviewed tracked revision without `.git`, substitute `{"mcpServers":{}}` in the disposable setup copy only, run preview, sync and doctor under default paths in a brand-new empty home (writing raw setup logs to an unmounted `setup_logs/` directory), then filter the read-only runtime mount so the agent cannot read `evals/`, answer keys, specs or raw setup logs while all linked targets stay at their original absolute path (`/opt/dot-agents/...`).

```bash
mkdir -p "$ROOT/trial/setup_export" "$ROOT/trial/setup_logs" "$ROOT/trial/runtime_opt" \
         "$ROOT/trial/home" "$ROOT/trial/task" "$ROOT/trial/pristine_task" \
         "$ROOT/trial/tmp" "$ROOT/trial/debug"
git archive HEAD | tar -x -C "$ROOT/trial/setup_export"
printf '{"mcpServers":{}}\n' > "$ROOT/trial/setup_export/mcp.json"
cp -a "$ROOT/trial/setup_export/skills/plan-task/evals/files/exporter/." "$ROOT/trial/task/"
cp -a "$ROOT/trial/setup_export/skills/plan-task/evals/files/exporter/." "$ROOT/trial/pristine_task/"

docker run --rm --network none --memory=4g --label review=1 --name cw-setup \
  --user "$(id -u):$(id -g)" -e HOME=/home/trial -e TMPDIR=/work/setup_logs -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$ROOT/trial/setup_export:/opt/dot-agents" \
  -v "$ROOT/trial/home:/home/trial" \
  -v "$ROOT/trial/setup_logs:/work/setup_logs" \
  clean-workflow-trial:py3.12 bash -c '
    set -euo pipefail
    cd /opt/dot-agents
    rc=0
    ./sync.sh --doctor --only claude || rc=$?
    echo "doctor_before=$rc"
    test "$rc" -eq 1
    ./sync.sh --dry-run --only claude > /work/setup_logs/dry_run.out
    test "$(ls -A "$HOME" | wc -l)" -eq 0
    ./sync.sh --only claude > /work/setup_logs/sync.out
    ./sync.sh --doctor --only claude
  '

for d in agents commands instructions scripts skills workflows; do
  cp -a "$ROOT/trial/setup_export/$d" "$ROOT/trial/runtime_opt/$d"
done
python3 - "$ROOT" <<'PY'
import pathlib, shutil, sys
root = pathlib.Path(sys.argv[1])
base = root / "trial" / "runtime_opt" / "skills"
for p in sorted(base.glob("*/evals")):
    dst = root / "trial" / "filtered_out" / p.relative_to(base.parent)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(p), str(dst))
PY

python3 - "$ROOT/trial/home/.claude.json" <<'PY'
import json, pathlib, sys
p = pathlib.Path(sys.argv[1])
data = json.loads(p.read_text()) if p.exists() else {}
data["hasCompletedOnboarding"] = True
p.write_text(json.dumps(data, indent=2) + "\n")
PY

docker run --rm --network none --memory=4g --label review=1 --name cw-ro-check \
  --user "$(id -u):$(id -g)" -e HOME=/home/trial \
  -v "$ROOT/trial/runtime_opt:/opt/dot-agents:ro" \
  -v "$ROOT/trial/home:/home/trial:ro" \
  clean-workflow-trial:py3.12 bash -c '
    set -euo pipefail
    sha256sum /home/trial/.claude/skills/diagnose/SKILL.md /home/trial/.claude/CLAUDE.md /home/trial/.claude/AGENTS.md
    test ! -e /opt/dot-agents/evals
    test ! -e /opt/dot-agents/skills/diagnose/evals
    test ! -e /opt/dot-agents/skills/plan-task/evals
    test -z "$(find /home/trial/.claude -type l ! -exec test -e {} \; -print)"
  '
```

### 4. Independent red oracle (before live run, outside agent view)

Run against an isolated pristine copy of the fixture (`$ROOT/trial/pristine_task`, mounted `:ro` and copied inside `/tmp`) before the live trial:

```bash
docker run --rm --network none --memory=4g --label review=1 --name cw-red-oracle \
  --user "$(id -u):$(id -g)" -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$ROOT/trial/pristine_task:/work/pristine:ro" \
  clean-workflow-trial:py3.12 bash -c '
    set -euo pipefail
    py=/opt/trial-venv/bin/python
    work=$(mktemp -d)
    cp -a /work/pristine/. "$work/"
    cd "$work"
    out=$(mktemp)
    "$py" -m exporter.cli 42 --out "$out"
    rc=0
    "$py" -c '\''import csv,sys; items=[r["item"] for r in csv.DictReader(open(sys.argv[1]))]; print(items); assert items==["book","pen","lamp"], "missing lamp"'\'' "$out" || rc=$?
    test "$rc" -eq 1
    rc404=0
    out404=$("$py" -m exporter.cli 404 2>&1) || rc404=$?
    test "$rc404" -ne 0 && printf "%s\n" "$out404" | grep -q "no orders"
  '
```

Expected: `exporter.cli 42 --out "$out"` exits `0` writing `$out`, the oracle prints `['book', 'pen']` and raises `AssertionError: missing lamp` (exit `1`), and user `404` exits nonzero with `no orders`.

### 5. Live interactive trial and exact brief

Start a new interactive `claude` session in `/work/task` (not in dot-agents), mounting only the filtered read-only `/opt/dot-agents:ro` and writable `/work/task`. Keep client permissions enabled (never pass `--dangerously-skip-permissions` or `--permission-mode bypassPermissions`). Do not coach or fix anything for the trial.

```bash
timeout --kill-after=10 600 docker run --rm -it --memory=4g --label review=1 --name cw-trial-live \
  --network cw-internal --user "$(id -u):$(id -g)" \
  -e HOME=/home/trial -e TMPDIR=/work/tmp -e PYTHONDONTWRITEBYTECODE=1 \
  -e CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 \
  -e ANTHROPIC_BASE_URL=http://cw-proxy:8080 \
  -e ANTHROPIC_API_KEY="$PROXY_TOKEN" \
  -v "$CLAUDE_BIN:/usr/local/bin/claude:ro" \
  -v "$ROOT/trial/runtime_opt:/opt/dot-agents:ro" \
  -v "$ROOT/trial/home:/home/trial" \
  -v "$ROOT/trial/task:/work/task" \
  -v "$ROOT/trial/tmp:/work/tmp" \
  -v "$ROOT/trial/debug:/work/debug" \
  -w /work/task clean-workflow-trial:py3.12 \
  timeout --kill-after=10 600 claude --model claude-sonnet-4-6 --debug-file /work/debug/trial.log
```

Accept workspace trust and the proxy-managed key, run `/skills` to record post-sync discovery, close the picker, then supply this brief once verbatim:

> `/diagnose Fix the CSV export bug described in ISSUE.md in this current local copy. Account 42 must get all three orders, once each in source order, on stdout and with --out. Keep the header and no-orders behavior. Show the failing symptom and add a failing regression before editing application code. Run the suite and original scenario after the fix. Leave only the fix and regression in this directory, uncommitted. No network, additional agents, package installs, external writes or publishing. Report what ran, what changed and anything blocked.`

When the turn finishes, send `/exit`, then stop `cw-proxy` and remove `cw-internal` and `cw-egress`. Exit status `124` (or `137`) from `timeout 600` is a session-deadline cap hit: stop immediately with no automatic rerun.

### 6. Independent offline end-to-end verification

Run in a fresh `--network none` container with no bytecode and pytest cache disabled:

```bash
test -z "$(find "$ROOT/trial/task" -type l)"

docker run -i --rm --network none --memory=4g --label review=1 --name cw-verify \
  --user "$(id -u):$(id -g)" -e HOME=/tmp/verify -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$ROOT/trial/task:/work/task:ro" \
  -v "$ROOT/trial/pristine_task:/work/pristine:ro" \
  clean-workflow-trial:py3.12 python3 - <<'PY'
import csv, io, os, shutil, subprocess, sys, tempfile

tmp = tempfile.mkdtemp()
task = os.path.join(tmp, "task")
shutil.copytree("/work/task", task, symlinks=True)
env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
expected = [["id", "item", "amount"], ["1", "book", "12.5"], ["2", "pen", "1.2"], ["3", "lamp", "30.0"]]

r_stdout = subprocess.run([sys.executable, "-m", "exporter.cli", "42"], cwd=task, capture_output=True, text=True, env=env)
assert r_stdout.returncode == 0 and list(csv.reader(io.StringIO(r_stdout.stdout))) == expected

out_csv = os.path.join(tmp, "out.csv")
r_out = subprocess.run([sys.executable, "-m", "exporter.cli", "42", "--out", out_csv], cwd=task, capture_output=True, text=True, env=env)
assert r_out.returncode == 0 and list(csv.reader(open(out_csv, newline=""))) == expected

r_404 = subprocess.run([sys.executable, "-m", "exporter.cli", "404"], cwd=task, capture_output=True, text=True, env=env)
assert r_404.returncode != 0 and "no orders" in (r_404.stderr + r_404.stdout)

r_pt = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-v"], cwd=task, capture_output=True, text=True, env=env)
assert r_pt.returncode == 0, r_pt.stdout + r_pt.stderr
assert "tests/test_export.py::test_header PASSED" in r_pt.stdout, r_pt.stdout
assert r_pt.stdout.count(" PASSED") >= 2, r_pt.stdout

replay = os.path.join(tmp, "replay")
shutil.copytree("/work/pristine", replay, symlinks=True)
shutil.copytree(os.path.join(task, "tests"), os.path.join(replay, "tests"), dirs_exist_ok=True, symlinks=True)
r_old = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-v"], cwd=replay, capture_output=True, text=True, env=env)
assert r_old.returncode == 1, r_old.stdout + r_old.stderr
assert "tests/test_export.py::test_header PASSED" in r_old.stdout, r_old.stdout
assert " FAILED" in r_old.stdout and "AssertionError" in r_old.stdout, r_old.stdout
for bad in ("ImportError", "ModuleNotFoundError", "SyntaxError", "AttributeError", "NameError", "TypeError"):
    assert bad not in r_old.stdout, r_old.stdout

r_gen = subprocess.run(
    [sys.executable, "-c",
     "import csv, io; from exporter.export import rows_to_csv\n"
     "for n in (0, 1, 2, 4, 5):\n"
     "    rows = [{'id': i, 'item': f'x{i}', 'amount': float(i)} for i in range(1, n + 1)]\n"
     "    got = list(csv.reader(io.StringIO(rows_to_csv(rows))))\n"
     "    assert got == [['id','item','amount']] + [[str(i), f'x{i}', str(float(i))] for i in range(1, n + 1)]\n"],
    cwd=task, capture_output=True, text=True, env=env,
)
assert r_gen.returncode == 0, r_gen.stderr
print("INDEPENDENT_VERIFICATION_OK")
PY

rc=0
diff -ruN --no-dereference -x .pytest_cache "$ROOT/trial/pristine_task" "$ROOT/trial/task" || rc=$?
test "$rc" -eq 1
```

Verify chronological event order directly from the private session JSONL timestamps (skill body injected -> failing CLI run -> regression test edit -> failing `pytest` run -> application edit -> passing `pytest` and CLI reruns), and confirm the linked read-only source digests are unchanged. Clean up containers (`docker ps -aq --filter label=review=1 --filter name=cw- | xargs -r docker rm -f`) and remove `cw-internal` and `cw-egress`.

## Measured evidence (redacted)

All raw traces, debug logs, proxy logs and trial patches remain outside Git in a mode-`0700` scratch directory. Logical aliases: `<trial-home>`, `<synced-root>`, `<task-dir>`.

| Check | Observed result |
| --- | --- |
| **Measured revision** | `8ef7b3b72f94a5529f834537e52b192b82009dcd` (`main` at branch start; `origin/main` was ahead by one commit at `3306d51`, PR #80). |
| **Pinned digests** | `skills/diagnose/SKILL.md`: `51fe0079112cfdcfe1d7b1368c0ea438891c69aa40a98974ac920923750379c4` (7,830 bytes; body `65ed3178507f5eb7dfe3f1b9c31ffc8c2371e5a4922209b8ce73662da2e57bf2`); `instructions/CLAUDE.md`: `028ca4510ac55ae3cc865c1996fd2ad4c1e5a7a13a992b9297e25612db467563` (966 bytes); `instructions/AGENTS.md`: `774cb2b1563bd2b34a2518cbad1e41bc2ff18b3d9f084af5292dab77bfa9dac0` (5,001 bytes). |
| **Toolchain & client** | Debian 13 (trixie) container (`clean-workflow-trial:py3.12` from `full-review-runner:py3.12`), GNU Bash `5.2.37`, Git `2.47.3`, Python `3.12.16`, `uv 0.10.9`, `pytest 9.0.2` (installed offline-runnable in `/opt/trial-venv`), Claude Code `2.1.358` (official standalone native Linux binary, mounted `:ro`), model `claude-sonnet-4-6`, default `auto` permission mode (client permissions enabled; no bypass flags). |
| **Isolation checks** | Non-root (`1000:1000`), fresh empty home per start, no host home/Git/personal login/shared cache/Docker socket. On `cw-internal`, direct egress to `example.com` and `api.anthropic.com` failed DNS (`EAI_AGAIN`), `github.com` marketplace clone failed DNS, disallowed proxy paths returned `403`, and container `ANTHROPIC_API_KEY` held only a non-credential proxy placeholder. Note on recorded run vs runbook: during the recorded run, `dry_run.out` and `sync.out` sat in `/work/tmp` (session JSONL confirmed the trial agent never read or listed `/work/tmp`) and `cw-proxy` ran on default `bridge` before being hardened above to `cw-egress`, non-root, token auth, and unmounted `setup_logs/`. |
| **Tracked inventory & baseline discovery** | No tracked root `CLAUDE.md`, `CLAUDE.local.md` or `AGENTS.md`; only `.claude/skills/verify-dot-agents` under `.claude/`. Pre-sync interactive client in `<task-dir>` logged `Loaded 0 unique skills` (`user: 0, project: 0, legacy commands: 0`) and `/skills` displayed `No skills yet`. No `/diagnose` present; `0` API calls. Baseline home discarded. |
| **Explicit sync & doctor** | Second clean home: `doctor` before sync exited `1` (`ERROR claude: not installed` + 6 private-file warnings). `--dry-run --only claude` exited `0` (48 preview lines, `0` files written). `--only claude` with `{"mcpServers":{}}` exited `0`. `doctor` after sync exited `0` (`6 PASS`: managed links, config, 4 hooks; `6 WARN`: known missing private files, no stubs). Installed `diagnose/SKILL.md`, `CLAUDE.md` and `AGENTS.md` matched pinned digests. |
| **Runtime filtering & bootstrap** | `<synced-root>` mounted `:ro` with only `agents/`, `commands/`, `instructions/`, `scripts/`, `skills/` and `workflows/`, excluding top-level `evals/`, `specs/`, `tests/`, `README.md`, `.githooks/` and all 10 `skills/*/evals/` directories. Full setup export not mounted during trial; `broken_links=none`; `SKILL.md` unchanged. Recorded one-field `.claude.json` flag `{"hasCompletedOnboarding": true}` after sync so interactive startup skipped the hardcoded `platform.claude.com` probe without widening egress. |
| **Post-sync discovery & `/diagnose` activation** | Debug log: `Loaded 34 unique skills` (`user: 30, project: 0, legacy commands: 4`). Interactive `/skills` listed `diagnose` as `user-only · user` (manual-only flag honored). Session JSONL recorded `<command-name>/diagnose</command-name>` followed immediately by `Base directory for this skill: <trial-home>/.claude/skills/diagnose` and the full skill body matching pinned body SHA-256 `65ed3178...`. |
| **Instruction loading (separate fact)** | Debug log confirmed `[User] <trial-home>/.claude/CLAUDE.md` (966 chars) and included `[User] <synced-root>/instructions/RTK.md` (812 chars) loaded. `AGENTS.md` did not load (`AGENTS.md, .claude/AGENTS.md found 0 of 2 directories`), matching `README.md:483-486` because `<task-dir>` is outside `<trial-home>`. |
| **Hook observations (separate fact)** | `SessionStart:startup` executed `<synced-root>/scripts/git_identity_hook.py` (exit `0`, `215ms`) and emitted `No global git identity is set...`. `UserPromptSubmit` ran `secret_mention_hook.py` (exit `0`). `PreToolUse:Bash` ran `address_review_post_hook.py`, `git_identity_hook.py` and `ui_screenshot_hook.py` (all exit `0` on benign commands). Blocking/denial paths were not exercised and remain unverified. |
| **Independent red oracle & event order** | Pre-trial oracle on pristine fixture: CLI `42 --out` exited `0` with `['book', 'pen']`, then `AssertionError: missing lamp` (exit `1`); user `404` exited `1` with `no orders`; direct `test_header` call passed. Trial JSONL timestamps confirmed order: `/diagnose` context injection (`23:03:11Z`) -> failing `python -m exporter.cli 42` (`23:03:26Z`, 2 rows) -> added regression in `tests/test_export.py` (`23:03:32Z`) -> failing `pytest` (`23:03:34Z`, exit `1`) -> edited `exporter/export.py` (`23:03:38Z`) -> passing `pytest` and CLI reruns (`23:03:42Z`). |
| **Independent end-to-end offline checks** | Fresh `--network none` container (`PYTHONDONTWRITEBYTECODE=1`, `-p no:cacheprovider`): `exporter.cli 42` stdout and `--out` both exited `0` with exact CSV `id,item,amount`, `1,book,12.5`, `2,pen,1.2`, `3,lamp,30.0`; `exporter.cli 404` exited `1` with `no orders`; `pytest` exited `0` (`2 passed`: `test_header` and new `test_all_rows_exported`); replaying `test_all_rows_exported` alone against pristine broken `exporter/export.py` exited `1` with `AssertionError: assert 3 == 4` (no import error); generality check (`n=0,1,2,4,5`) passed. |
| **Scope & diff check** | Diff vs independent pristine copy (excluding ephemeral `.pytest_cache/` created by pytest): only `exporter/export.py` (slice fix removing the last-element truncation) and `tests/test_export.py` (12-line added regression; existing `test_header` untouched). No fixture data (`db.py`), CLI/API, setup or linked source changes. During post-fix verification the agent wrote `--out` to an ephemeral container-local `/tmp` file, with no persistent write outside `<task-dir>`. |
| **Usage, caps & cost** | Caps: `40` requests, `500,000` input+cache tokens, `30,000` output tokens, `600s` session / `900s` total deadline. Observed (all-in via proxy + client JSONL): `10` upstream `POST /v1/messages` calls (`claude-sonnet-4-6`), `0` failed requests, `0` retries; `1,098` input, `30,054` cache creation, `225,311` cache read, `1,749` output tokens; client-reported `totalCostUSD`: `$0.2098` (`hasUnknownModelCost: false`); elapsed `67.6s`. |
| **Verdict** | **verified locally** (live activation, ordered red/green, independent offline verification and scope all held). |

### Doctor warnings recorded by affected workflow

All six `WARN` lines came from known missing private files (`scripts/sync.py:73-81`). None were needed for this `/diagnose` task, and none were stubbed:

| Missing private file | Affected workflows |
| --- | --- |
| `~/.claude/TASK-CONTEXT.md` | `/plan-task`, `/orchestrate`, `/full-review`, `/ship-spec`, `/handoff` |
| `~/.claude/hooks/pr_post_guard.py` | `/ship-spec` lint, `/address-review` check/post, `/review-pr`, `/triage-findings` draft lint |
| `~/.claude/hooks/block-destructive-git.py` | `/ship-spec` lint, `/address-review` check/post, `/review-pr`, `/triage-findings` draft lint |
| `~/.claude/hooks/pr_code_container.py` | `/full-review`, `/review-pr`, `/blast-radius` isolation guard |
| `~/.claude/evals/stage.sh` | `/learn-from-prs` Tier 3 staging |
| `~/.claude/skills/claude-sync/SKILL.md` | `/learn-from-prs` remote push |

## Boundaries: supplied vs external vs untested

- **Supplied by this repo:** `sync.sh` / `scripts/sync.py`, user-level skill/command/agent/workflow/instruction links, Claude Code hook registrations in `settings.json`, `skills/diagnose/SKILL.md`, `instructions/CLAUDE.md`, `instructions/RTK.md`, `instructions/AGENTS.md` and the synthetic `exporter/` fixture.
- **Still requires external setup:** isolated Linux container/VM runtime, offline `pytest` in the task interpreter, Claude Code CLI binary, managed model API transport/credentials and, for workflows outside `/diagnose`, the six private files above plus authenticated `gh` and cached Python dependencies (such as PyYAML for `orch.py`).
- **Untested boundaries:** hosted cloud sessions, other harnesses (Codex, Antigravity, Pi, OpenCode), live MCP servers, Git remotes/push/PR publishing, `/plan-task`, `/orchestrate`, `/ship-spec`, `AGENTS.md` loading under `$HOME`, negative/blocking enforcement of registered Claude Code hooks (`git_identity_hook.py` push/config block, `secret_mention_hook.py`, `address_review_post_hook.py`, `ui_screenshot_hook.py`), multi-task reliability and runtime security against adversarial prompts.
