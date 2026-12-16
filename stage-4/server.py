import os
import socket
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import traceback

from policy import REFERENCE_BY_DEFAULT, select_upgrades
from service import ExposureService
from validation import Fault, encode, invalid


class Server(ThreadingHTTPServer):
    request_queue_size = 256

    def __init__(self, port, service):
        self.service = service
        directory = Path(__file__).with_name("dashboard")
        self.dashboard = {
            "/dashboard": ("text/html; charset=utf-8", (directory / "index.html").read_bytes()),
            "/dashboard.css": ("text/css; charset=utf-8", (directory / "dashboard.css").read_bytes()),
            "/dashboard.js": ("text/javascript; charset=utf-8", (directory / "dashboard.js").read_bytes()),
        }
        super().__init__(("0.0.0.0", port), Handler)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Exposure"
    sys_version = ""

    def setup(self):
        self.request.settimeout(12)
        self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        super().setup()

    def log_message(self, _format, *_args):
        # Never log tokens or bodies.
        pass

    def send_body(self, status, body, content_type="application/json; charset=utf-8"):
        self.send_response(status)
        if status != 204:
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def read_chunked(self):
        chunks = bytearray()
        while True:
            line = self.rfile.readline(4096)
            size, _, _options = line.partition(b";")
            try:
                length = int(size.strip(), 16)
            except ValueError:
                invalid("Invalid chunk length.")
            if length < 0 or not line.endswith(b"\r\n"):
                invalid("Invalid chunk framing.")
            if length == 0:
                while True:
                    trailer = self.rfile.readline(8192)
                    if trailer == b"\r\n":
                        return chunks
                    if not trailer.endswith(b"\r\n"):
                        invalid("Invalid chunk trailer.")
            chunks.extend(self.rfile.read(length))
            if self.rfile.read(2) != b"\r\n":
                invalid("Invalid chunk framing.")

    def read_body(self):
        transfer = self.headers.get("Transfer-Encoding", "")
        lengths = self.headers.get_all("Content-Length", [])
        if transfer:
            if lengths or transfer.lower() != "chunked":
                invalid("Unsupported body framing.")
            return self.read_chunked()
        if not lengths:
            return b""
        if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdecimal():
            invalid("Invalid Content-Length.")
        length = int(lengths[0])
        raw = self.rfile.read(length)
        if len(raw) != length:
            invalid("The request body ended early.")
        return raw

    def dispatch(self):
        content_type = "application/json; charset=utf-8"
        try:
            raw = self.read_body()
            asset = self.server.dashboard.get(self.path.partition("?")[0]) if self.command == "GET" else None
            if asset is None:
                status, body = self.server.service.respond(self.command, self.path, self.headers, raw)
            else:
                status, (content_type, body) = 200, asset
        except Fault as error:
            self.close_connection = True
            status, body = error.status, encode(error.body)
        except (TimeoutError, ConnectionError):
            self.close_connection = True
            return
        except Exception:
            traceback.print_exc()
            self.close_connection = True
            status = 500
            body = b'{"error":{"code":"internal_error","message":"An internal error occurred."}}'
        try:
            self.send_body(status, body, content_type)
        except (TimeoutError, ConnectionError):
            self.close_connection = True

    do_GET = dispatch
    do_POST = dispatch


def main():
    sys.set_int_max_str_digits(0)
    mode = os.environ.get("EXPOSURE_POLICY", "default")
    if mode not in {"default", "reference", "alternative"}:
        raise SystemExit("EXPOSURE_POLICY must be default, reference or alternative")
    directory = os.environ.get("EXPOSURE_DATA", "./data")
    reference = REFERENCE_BY_DEFAULT if mode == "default" else mode == "reference"
    service = ExposureService(directory, select_upgrades, reference=reference)
    port = int(os.environ.get("PORT", "8080"))
    with Server(port, service) as server:
        print(f"Exposure listening on port {server.server_port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
