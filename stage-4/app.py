"""Stage 1: shared counter service (R1-R7)."""
from __future__ import annotations
import json, os, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

_lock = threading.Lock()
_value = 0

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def send_json(self, status, payload):
        body = b"" if payload is None else json.dumps(payload).encode()
        self.send_response(status)
        if body: self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body: self.wfile.write(body)
    def read_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""
    def send_html(self, body: bytes) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        global _value
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path == "/":
            with _lock: v = _value
            html = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>Counter</title></head><body>
<div data-testid="counter-value">{v}</div>
<button data-testid="increment-button">Increment</button>
<script>
const el=document.querySelector('[data-testid="counter-value"]');
async function load(){{ const r=await fetch('/counter'); const d=await r.json(); el.textContent=String(d.value); }}
document.querySelector('[data-testid="increment-button"]').addEventListener('click', async () => {{
  const r = await fetch('/counter/increment', {{method:'POST'}}); const d = await r.json(); el.textContent=String(d.value);
}});
load();
</script></body></html>"""
            return self.send_html(html.encode())
        if path == "/health": return self.send_json(200, {"status":"ok"})
        if path == "/counter":
            with _lock: v = _value
            return self.send_json(200, {"value": v})
        return self.send_json(404, {"error":{"code":"not_found","message":"not_found"}})
    def do_POST(self):
        global _value
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path == "/counter/increment":
            raw = self.read_body()
            try: data = json.loads(raw) if raw else {}
            except ValueError: data = None
            # P4-R12/R13: validate, add, and capture response all inside one lock hold.
            with _lock:
                if not isinstance(data, dict):
                    return self.send_json(400, {"error":{"code":"malformed_request","message":"malformed_request"}})
                by = data.get("by", 1)
                if isinstance(by, bool) or not isinstance(by, int) or by < 1:
                    return self.send_json(400, {"error":{"code":"validation_failed","message":"by must be an integer >= 1"}})
                _value += by; v = _value
            return self.send_json(200, {"value": v})
        if path == "/_test/reset":
            raw = self.read_body()
            try: data = json.loads(raw) if raw else {}
            except ValueError: data = None
            v = data.get("value") if isinstance(data, dict) else None
            # Fixtures always valid per spec; be defensive otherwise.
            if not isinstance(v, int) or isinstance(v, bool):
                return self.send_json(400, {"error":{"code":"malformed_request","message":"malformed_request"}})
            with _lock: _value = v
            return self.send_json(204, None)
        return self.send_json(404, {"error":{"code":"not_found","message":"not_found"}})

class Server(ThreadingHTTPServer):
    request_queue_size = 256
    daemon_threads = True

def main():
    port = int(os.environ.get("PORT", "8080"))
    print(f"listening on 0.0.0.0:{port}", flush=True)
    Server(("0.0.0.0", port), Handler).serve_forever()

if __name__ == "__main__":
    main()
