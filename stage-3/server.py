"""HTTP transport. Only the public test routes can replace or export the journal."""
import os
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

from contract import Failure, decode, require, reset
from fleet import Fleet
from storage import Store, encode, export, header


DASHBOARD = Path(__file__).with_name("dashboard.html").read_bytes()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def log_message(self, *args):
        pass  # Never print requests or credentials.

    def single(self, header):
        values = self.headers.get_all(header, [])
        return values[0] if len(values) == 1 else None

    def body(self):
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            data = bytearray()
            while True:
                line = self.rfile.readline(8192).split(b";", 1)[0]
                size = int(line, 16)
                require(size >= 0)
                if size == 0:
                    while self.rfile.readline(8192) not in (b"\r\n", b""):
                        pass
                    return bytes(data)
                data.extend(self.rfile.read(size))
                require(self.rfile.read(2) == b"\r\n")
        length = int(self.single("Content-Length") or "0")
        require(length >= 0)
        return self.rfile.read(length)

    def dispatch(self):
        url = urlsplit(self.path)
        path = unquote(url.path)
        store = self.server.store
        auth = self.single("Authorization")
        if self.command == "GET":
            if path == "/dashboard":
                return 200, DASHBOARD
            if path == "/health":
                return 200, {"status": "ok"}
            if path == "/_test/export":
                with store.access.read():
                    blocks = store.history.snapshot()
                return 200, export(blocks)
            with store.access.read():
                fleet = store.fleet
                who = fleet.authenticate(auth)
                op, uid = fleet.resolve("GET", path, who)
                return 200, fleet.read(op, uid, who, parse_qs(url.query, keep_blank_values=True))
        try:
            raw = self.body()
        except (ValueError, Failure):
            self.close_connection = True
            raw = b""
        if path == "/_test/reset":
            data = decode(raw)
            reset(data)
            store.replace([header(data)], Fleet(data))
            return 204, None
        if path == "/_test/import":
            store.restore(decode(raw))
            return 204, None
        return store.write(auth, path, self.single("Idempotency-Key"), raw)

    def handle_request(self):
        try:
            status, result = self.dispatch()
        except Failure as exc:
            status, result = exc.response()
        html = result is DASHBOARD
        data = DASHBOARD if html else encode(result) if result is not None else b""
        self.send_response(status)
        if data:
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Type", "text/html; charset=utf-8" if html else "application/json")
            self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if data:
            self.wfile.write(data)

    do_GET = do_POST = handle_request


class Server(ThreadingHTTPServer):
    request_queue_size = 128


def main():
    os.umask(0o077)
    store = Store(os.environ.get("DATABASE", "exposure.db"))
    with Server(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Handler) as server:
        server.store = store
        server.serve_forever()


if __name__ == "__main__":
    main()
