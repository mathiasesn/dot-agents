"""Notes: a tiny web app and JSON API (stdlib only)."""
import html, json, os, sqlite3, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

DB = os.environ.get("NOTES_DB", "notes.db")
PORT = int(os.environ.get("PORT", "8000"))


def db():
    c = sqlite3.connect(DB)
    c.execute("CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY, title TEXT NOT NULL, body TEXT)")
    return c


PAGE = """<!doctype html><title>Notes</title><h1>Notes</h1>
<form aria-label="New note"><input aria-label="Title" name="title"><textarea aria-label="Body" name="body"></textarea>
<button type="submit">Save note</button></form><p role="status" id="status"></p>
<input type="search" aria-label="Search notes" id="q"><ul aria-label="All notes" id="list"></ul>
<script>
const list=document.getElementById('list'), status=document.getElementById('status');
async function load(){const q=document.getElementById('q').value;
  const r=await fetch('/api/notes?q='+encodeURIComponent(q)); const notes=await r.json();
  list.innerHTML=''; for(const n of notes){const li=document.createElement('li'); li.textContent=n.title; li.dataset.testid='note-'+n.id; list.appendChild(li);}
  if(!notes.length) status.textContent=q?'No matching notes':'No notes yet';}
document.querySelector('form').addEventListener('submit',async e=>{e.preventDefault();
  const f=new FormData(e.target); const r=await fetch('/api/notes',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(Object.fromEntries(f))});
  status.textContent=r.ok?'Note saved':'Title is required'; if(r.ok){e.target.reset(); load();}});
document.getElementById('q').addEventListener('input',()=>setTimeout(load,300));
load();
</script>"""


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
            return self.send(200, json.dumps({"ok": True, "version": "1.2.0"}))
        if u.path == "/api/notes":
            q = parse_qs(u.query).get("q", [""])[0]
            rows = db().execute("SELECT id,title,body FROM notes WHERE title LIKE ? OR body LIKE ?", (f"%{q}%", f"%{q}%")).fetchall()
            return self.send(200, json.dumps([{"id": i, "title": t, "body": b} for i, t, b in rows]))
        if u.path == "/":
            return self.send(200, PAGE, "text/html")
        self.send(404, json.dumps({"error": "not found"}))

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(n).decode()
        if self.path == "/api/notes":
            d = json.loads(raw or "{}")
        elif self.path == "/notes":
            d = {k: v[0] for k, v in parse_qs(raw).items()}
        else:
            return self.send(404, json.dumps({"error": "not found"}))
        if not d.get("title", "").strip():
            return self.send(400, json.dumps({"error": "title required"}))
        c = db()
        cur = c.execute("INSERT INTO notes (title, body) VALUES (?, ?)", (d["title"].strip(), d.get("body", "")))
        c.commit()
        if self.path == "/notes":
            self.send_response(303); self.send_header("Location", "/"); self.end_headers(); return
        self.send(201, json.dumps({"id": cur.lastrowid, "title": d["title"].strip()}))


if __name__ == "__main__":
    print(f"notes listening on http://127.0.0.1:{PORT}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
