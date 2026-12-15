"""Stage 1: shared counter service (R1-R6). Stdlib only."""
from __future__ import annotations
import json, os, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

lock = threading.Lock()
state = {"value": 0}
PAGE = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>Counter</title></head><body>
<div data-testid="counter-value">0</div>
<button data-testid="increment-button">Increment</button>
<script>
async function load(){const r=await fetch('/counter');const d=await r.json();document.querySelector('[data-testid="counter-value"]').textContent=d.value;}
document.querySelector('[data-testid="increment-button"]').addEventListener('click',async()=>{const r=await fetch('/counter/increment',{method:'POST'});const d=await r.json();document.querySelector('[data-testid="counter-value"]').textContent=d.value;});
load();
</script></body></html>"""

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
    def do_GET(self):
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path == "/":
            body = PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers(); self.wfile.write(body); return
        if path == "/health": return self.send_json(200, {"status": "ok"})
        if path == "/counter":
            with lock: v = state["value"]
            return self.send_json(200, {"value": v})
        return self.send_json(404, {"error": {"code": "not_found", "message": "not_found"}})
    def do_POST(self):
        path = urlparse(self.path).path.rstrip("/") or "/"
        raw = self.read_body()
        if path == "/counter/increment":
            amt = 1
            if raw.strip():
                try: data = json.loads(raw)
                except ValueError: return self.send_json(400, {"error": {"code": "malformed_request", "message": "malformed_request"}})
                if not isinstance(data, dict):
                    return self.send_json(400, {"error": {"code": "malformed_request", "message": "malformed_request"}})
                if "by" in data:
                    amt = data["by"]
                    if isinstance(amt, bool) or not isinstance(amt, int) or amt < 1:
                        return self.send_json(400, {"error": {"code": "malformed_request", "message": "malformed_request"}})
            with lock:
                state["value"] += amt; v = state["value"]
            return self.send_json(200, {"value": v})
        if path == "/_test/reset":
            try: data = json.loads(raw) if raw.strip() else {}
            except ValueError: return self.send_json(400, {"error": {"code": "malformed_request", "message": "malformed_request"}})
            v = data.get("value") if isinstance(data, dict) else None
            if not isinstance(v, int) or isinstance(v, bool) or not (0 <= v <= 1000000):
                return self.send_json(400, {"error": {"code": "malformed_request", "message": "malformed_request"}})
            with lock: state["value"] = v
            return self.send_json(204, None)
        return self.send_json(404, {"error": {"code": "not_found", "message": "not_found"}})

class Server(ThreadingHTTPServer):
    request_queue_size = 256
    daemon_threads = True

def main():
    port = int(os.environ.get("PORT", "8080"))
    print(f"listening on 0.0.0.0:{port}", flush=True)
    Server(("0.0.0.0", port), Handler).serve_forever()

if __name__ == "__main__":
    main()
