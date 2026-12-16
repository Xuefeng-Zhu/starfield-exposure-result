"""HTTP interface for the Exposure stage-1 service (stdlib only)."""
import copy
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from logic import Service
from store import EventLog

LOCK = threading.RLock()
SERVICE = None


def build_service(state_file):
    log = EventLog(state_file)
    events = log.load()
    last_replace = -1
    state = None
    for i, ev in enumerate(events):
        if ev.get("type") == "replace":
            last_replace = i
            state = copy.deepcopy(ev.get("state"))
    service = Service(state=state, persist=lambda e: log.append(e))
    for ev in events[last_replace + 1:]:
        if ev.get("type") != "req":
            continue
        headers = {"idempotency-key": ev.get("key", "")}
        status, obj = service.handle(
            ev.get("method", "POST"), ev.get("path", "/"), {}, headers,
            raw=b"", parsed_body=copy.deepcopy(ev.get("body")),
            token_override=ev.get("token"), replay=True,
        )
        if status != ev.get("status") or obj != ev.get("response"):
            raise RuntimeError(
                "replay mismatch for %s %s: %r != %r"
                % (ev.get("method"), ev.get("path"), (status, obj),
                   (ev.get("status"), ev.get("response"))))
    return service


def read_body(handler):
    te = (handler.headers.get("Transfer-Encoding") or "").lower()
    if "chunked" in te:
        chunks = []
        while True:
            line = handler.rfile.readline(65536)
            if not line:
                break
            try:
                size = int(line.strip().split(b";")[0] or b"0", 16)
            except ValueError:
                break
            if size == 0:
                # consume trailers up to blank line
                while True:
                    trailer = handler.rfile.readline(65536)
                    if trailer in (b"\r\n", b"\n", b""):
                        break
                break
            chunks.append(handler.rfile.read(size))
            handler.rfile.readline(65536)  # trailing CRLF
        return b"".join(chunks)
    length = handler.headers.get("Content-Length")
    if length is None:
        return b""
    try:
        n = int(length)
    except ValueError:
        return b""
    if n <= 0:
        return b""
    return handler.rfile.read(n)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 256


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "ExposureStage1/1.0"

    def setup(self):
        super().setup()
        try:
            import socket
            self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except Exception:
            pass

    def log_message(self, fmt, *args):
        pass

    def _handle(self, method):
        try:
            raw = read_body(self) if method != "HEAD" else b""
        except Exception:
            raw = b""
        parsed_url = urlparse(self.path)
        path = unquote(parsed_url.path)
        query = parse_qs(parsed_url.query, keep_blank_values=True)
        headers = {}
        for k, v in self.headers.items():
            headers[k.lower()] = v
        try:
            with LOCK:
                status, obj = SERVICE.handle(method, path, query, headers, raw=raw)
        except Exception:
            status, obj = 500, {"error": {"code": "internal_error", "message": "internal_error"}}
        if obj is None:
            payload = b""
        else:
            payload = json.dumps(obj, ensure_ascii=False,
                                 separators=(",", ":")).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if method != "HEAD" and payload:
                self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PUT(self):
        self._handle("PUT")

    def do_PATCH(self):
        self._handle("PATCH")

    def do_DELETE(self):
        self._handle("DELETE")

    def do_HEAD(self):
        self._handle("HEAD")

    def do_OPTIONS(self):
        self._handle("OPTIONS")


def main():
    global SERVICE
    port = int(os.environ.get("PORT", "8080"))
    here = os.path.dirname(os.path.abspath(__file__))
    state_file = (
        os.environ.get("EXPOSURE_STATE_FILE")
        or os.environ.get("STATE_FILE")
        or os.path.join(here, "data", "state.jsonl")
    )
    SERVICE = build_service(state_file)
    server = Server(("0.0.0.0", port), Handler)
    sys.stderr.write("listening on %d (state=%s)\n" % (port, state_file))
    sys.stderr.flush()
    server.serve_forever()


if __name__ == "__main__":
    main()
