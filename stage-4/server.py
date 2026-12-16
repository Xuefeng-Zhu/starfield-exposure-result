"""HTTP routing and authentication. Request data never enters access logs."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import os
import sys
from urllib.parse import unquote, parse_qsl

from fleet import Fleet
from journal import Journal, restore, allowed, header, ADVISORY_ACTIONS
from schema import Problem, encode, parse, require, reset, secret, validate

DASHBOARD = Path(__file__).with_name("dashboard.html").read_bytes()
READERS = {"summary": ("ops",), "advisories": ("ops",),
           "deployments": ("team", "ops"), "exposures": ("team", "ops")}


def route(path, write):
    parts = path.split("/")[1:]
    if write:
        if len(parts) == 1 and parts[0] in ("tokens", "releases", "plans", "advisories", "yanks", "freezes", "acceptances"):
            return parts[0], None
        if len(parts) == 3:
            if parts[0] == "deployments" and parts[2] in ("scans", "changes"):
                return parts[2], parts[1]
            if parts[0] == "advisories" and parts[2] in ADVISORY_ACTIONS:
                return parts[2], parts[1]
    else:
        if len(parts) == 1 and parts[0] in ("summary", "exposures"):
            return parts[0], None
        if len(parts) == 2 and parts[0] in ("deployments", "advisories"):
            return parts[0], parts[1]
    raise Problem(404, "not_found")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def log_message(self, *args):
        pass

    def incoming(self):
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            chunks = bytearray()
            while True:
                size = int(self.rfile.readline().split(b";")[0], 16)
                require(size >= 0)
                if not size:
                    while self.rfile.readline() not in (b"\r\n", b""):
                        pass
                    return bytes(chunks)
                chunks.extend(self.rfile.read(size))
                require(self.rfile.read(2) == b"\r\n")
        size = int(self.headers.get("Content-Length", 0))
        require(size >= 0)
        return self.rfile.read(size)

    def dispatch(self, raw):
        path, _, query = self.path.partition("?")
        path = unquote(path)
        write = self.command == "POST"
        store = self.server.store
        if not write and path == "/dashboard":
            return 200, DASHBOARD
        if not write and path == "/health":
            return 200, b'{"status":"ok"}'
        if write and path == "/_test/reset":
            initial = parse(raw)
            reset(initial)
            store.replace(Fleet(initial), header(initial))
            return 204, b""
        if write and path == "/_test/import":
            store.replace(*restore(parse(raw)))
            return 204, b""
        with store.gate.access(write):
            if not write and path == "/_test/export":
                return 200, store.archive.export()
            fleet = store.fleet
            auth = self.headers.get("Authorization", "")
            token = auth[7:] if auth.startswith("Bearer ") else ""
            actor = fleet.callers.get(secret(token)) if token else None
            if actor is None:
                raise Problem(401, "unauthenticated")
            action, target = route(path, write)
            permitted = allowed(actor, action) if write else actor.split("/")[0] in READERS[action]
            if not permitted:
                raise Problem(403, "forbidden")
            if target is not None:
                if action == "advisories" or action in ADVISORY_ACTIONS:
                    if target not in fleet.advisories:
                        raise Problem(404, "not_found")
                else:
                    fleet.visible(actor, target)
            if write:
                body = parse(raw)
                validate(action, body, advisory=fleet.advisories.get(target))
                keys = self.headers.get_all("Idempotency-Key", [])
                require(len(keys) == 1 and 1 <= len(keys[0]) <= 200)
                return store.submit(actor, keys[0], action, target, body)
            params = parse_qsl(query, keep_blank_values=True)
            require(len(dict(params)) == len(params))
            params = dict(params)
            if action == "advisories":
                result = {"advisory": fleet.advisories[target]}
            elif action == "deployments":
                result = {"deployment": fleet.deployment(target, fleet.as_of(params))}
            elif action == "summary":
                result = fleet.summary(*fleet.read_days(params))
            else:
                result = fleet.exposures(actor, params)
            return 200, encode(result)

    def handle_request(self):
        try:
            status, payload = self.dispatch(self.incoming())
        except Problem as exc:
            status, payload = exc.status, encode(exc.body)
        except (ValueError, OverflowError, RecursionError):
            status, payload = 422, encode(Problem().body)
        self.send_response(status)
        if payload:
            content = "text/html; charset=utf-8" if payload is DASHBOARD else "application/json"
            self.send_header("Content-Type", content)
            self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if payload:
            self.wfile.write(payload)

    do_GET = do_POST = handle_request


if __name__ == "__main__":
    sys.set_int_max_str_digits(0)
    ThreadingHTTPServer.request_queue_size = 256
    state = Journal(os.getenv("DATA_DIR", "/data"))
    server = ThreadingHTTPServer(("0.0.0.0", int(os.getenv("PORT", 8080))), Handler)
    server.store = state
    server.serve_forever()
