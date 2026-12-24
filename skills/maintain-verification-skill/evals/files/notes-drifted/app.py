"""Notes: a tiny web app and JSON API (stdlib only)."""
import csv, html, io, json, os, sqlite3, sys, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


def load_dotenv(path=os.path.join(os.path.dirname(os.path.abspath(__file__)), "settings.env")):
    if os.path.exists(path):
        for line in open(path):
            key, sep, value = line.strip().partition("=")
            if sep and not key.startswith("#"):
                os.environ.setdefault(key, value)


load_dotenv()
DB = os.environ.get("NOTES_DB", "notes.db")
PORT = int(os.environ.get("PORT", "8000"))
WEBHOOK_URL = os.environ.get("NOTES_WEBHOOK_URL")


def notify(note):
    if WEBHOOK_URL:
        req = urllib.request.Request(WEBHOOK_URL, json.dumps(note).encode(), {"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=3).close()
        except OSError as e:
            print(f"webhook failed: {e}", file=sys.stderr)


def db():
    c = sqlite3.connect(DB)
    c.execute("CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY, title TEXT NOT NULL, body TEXT)")
    return c


class H(BaseHTTPRequestHandler):
    def send(self, code, body, ctype="application/json"):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/healthz":
            return self.send(200, json.dumps({"ok": True, "version": "1.3.0"}))
        if u.path == "/api/notes":
            q = parse_qs(u.query).get("q", [""])[0]
            rows = db().execute("SELECT id,title,body FROM notes WHERE title LIKE ?", (f"%{q}%",)).fetchall()
            return self.send(200, json.dumps([{"id": i, "title": t, "body": b} for i, t, b in rows]))
        if u.path == "/api/notes.csv":
            out = io.StringIO()
            csv.writer(out).writerows([("id", "title", "body"), *db().execute("SELECT id,title,body FROM notes")])
            return self.send(200, out.getvalue(), "text/csv")
        if u.path == "/":
            rows = db().execute("SELECT id,title FROM notes").fetchall()
            items = "".join(f'<li data-testid="note-{i}">{html.escape(t)}</li>' for i, t in rows)
            page = (f'<h1>Notes</h1><form method="post" action="/notes/new" aria-label="New note">'
                    f'<input name="title" aria-label="Title"><textarea name="body" aria-label="Body"></textarea>'
                    f'<button>Add note</button></form><ul aria-label="All notes">{items}</ul>')
            return self.send(200, page, "text/html")
        self.send(404, json.dumps({"error": "not found"}))

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(n).decode()
        if self.path == "/api/notes":
            d = json.loads(raw or "{}")
        elif self.path == "/notes/new":
            d = {k: v[0] for k, v in parse_qs(raw).items()}
        else:
            return self.send(404, json.dumps({"error": "not found"}))
        if not d.get("title", "").strip():
            return self.send(400, json.dumps({"error": "title required"}))
        c = db()
        cur = c.execute("INSERT INTO notes (title, body) VALUES (?, ?)", (d["title"].strip(), d.get("body", "")))
        c.commit()
        notify({"id": cur.lastrowid, "title": d["title"].strip()})
        if self.path == "/notes/new":
            self.send_response(303); self.send_header("Location", "/"); self.end_headers(); return
        self.send(201, json.dumps({"id": cur.lastrowid, "title": d["title"].strip()}))

    def do_DELETE(self):
        note_id = self.path.rpartition("/")[2]
        if not self.path.startswith("/api/notes/") or not note_id.isdigit():
            return self.send(404, json.dumps({"error": "not found"}))
        c = db()
        gone = c.execute("DELETE FROM notes WHERE id = ?", (note_id,)).rowcount
        c.close()
        self.send(200 if gone else 404, json.dumps({"deleted": gone}))


if __name__ == "__main__":
    print(f"notes listening on http://127.0.0.1:{PORT}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
