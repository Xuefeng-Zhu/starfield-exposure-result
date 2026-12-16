"""HTTP adapter. The lock covers authorization through commit and response encoding."""

import hashlib
import os
import re
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

from storage import Journal, State, encode
from validation import Refusal, mutation, parse, require


READ = {
    "deployments": ("ops", "team"), "advisories": ("ops",),
    "exposures": ("ops", "team"), "summary": ("ops",),
}
WRITE = {
    "tokens": ("ops",), "releases": ("feed",), "advisories": ("feed",), "plans": ("ops",),
    "exploited": ("feed",), "scans": ("scanner",), "changes": ("ops",),
    "yanks": ("feed",), "freezes": ("ops", "team"),
    "amendments": ("feed",), "withdrawal": ("feed",), "acceptances": ("ops", "team"),
}
POST = re.compile(r"/(?:tokens|releases|advisories|plans|yanks|freezes|acceptances"
                  r"|advisories/[^/]+/(?:exploited|amendments|withdrawal)"
                  r"|deployments/[^/]+/(?:scans|changes))")
GET = re.compile(r"/(?:summary|exposures|(?:deployments|advisories)/[^/]+)")
PUBLIC = {
    "/dashboard": ("index.html", "text/html; charset=utf-8"),
    "/dashboard/style.css": ("style.css", "text/css; charset=utf-8"),
    "/dashboard/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/favicon.ico": ("mark.svg", "image/svg+xml"),
}


def read(fleet, caller, path, query):
    require(GET.fullmatch(path), 404, "not_found")
    resource = path.split("/")[1]
    require(caller[0] in READ[resource], 403, "forbidden")
    params = dict(parse_qsl(query, keep_blank_values=True))
    if resource == "summary":
        return fleet.history.summary(*fleet.history.view(params, fleet.day))
    if resource == "exposures":
        return fleet.exposures(caller, params)
    name = path.split("/")[2]
    fleet.check_path(resource, name, caller)
    if resource == "deployments":
        day = fleet.history.query_day(params, fleet.day)
        return {"deployment": fleet.history.at(name, day)[0]}
    return {"advisory": fleet.advisories[name]}


def write(store, caller, path, raw, key):
    require(POST.fullmatch(path), 404, "not_found")
    fleet = store.state.fleet
    parts = path.split("/")
    action = parts[-1]
    name = parts[2] if len(parts) == 4 else None
    valid_key = key is not None and 1 <= len(key) <= 200
    previous = store.state.retries.get((caller, key))
    request = raw
    try:
        require(caller[0] in WRITE[action], 403, "forbidden")
        if name is not None:
            fleet.check_path(parts[1], name, caller)
        body = parse(raw)
        eco = fleet.advisories[name]["ecosystem"] if action == "amendments" else None
        mutation(action, body, eco)
        require(valid_key)
        request = encode(body)
        if previous:
            old_path, digest, status, response = previous
            require(old_path == path and digest == hashlib.sha256(request).hexdigest(),
                    409, "idempotency_key_reuse")
            return status, response
        status, result = fleet.apply(action, name, body, caller)
    except Refusal as error:
        if previous or not valid_key:
            raise
        if request is raw:
            # A path may become valid later. Compare a retry of the first
            # refusal the same way as a validated request, ignoring JSON spacing.
            try:
                request = encode(parse(raw))
            except (Refusal, RecursionError):
                pass
        status, result = error.status, error.body
    response = encode(result)
    store.append(caller, key, path, hashlib.sha256(request).hexdigest(), request, status, response)
    return status, response


def dispatch(store, method, url, headers, raw):
    target = urlsplit(url)
    path = unquote(target.path)
    if method == "GET":
        if path == "/health":
            return 200, b'{"status":"ok"}'
        if path == "/_test/export":
            return 200, store.state.export()
    elif path == "/_test/reset":
        initial = parse(raw)
        require(initial is not None)
        store.replace(State(initial))
        return 204, b""

    auth = headers.get("Authorization", "")
    scheme, _, token = auth.partition(" ")
    caller = store.state.fleet.callers.get(token)
    require(scheme.lower() == "bearer" and caller, 401, "unauthenticated")
    if method == "GET":
        return 200, encode(read(store.state.fleet, caller, path, target.query))
    return write(store, caller, path, raw, headers.get("Idempotency-Key"))


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True
    timeout = 30

    def log_message(self, *args):
        pass

    def handle_api(self):
        content_type = "application/json"
        try:
            try:
                size = int(self.headers.get("Content-Length", "0"))
                require(size >= 0)
            except ValueError:
                self.close_connection = True
                raise Refusal() from None
            data = self.rfile.read(size)
            path = unquote(urlsplit(self.path).path)
            if self.command == "GET" and path in PUBLIC:
                filename, content_type = PUBLIC[path]
                status, response = 200, (Path(__file__).parent / "dashboard" / filename).read_bytes()
            elif self.command == "POST" and path == "/_test/import":
                # Reconstruct off the lock. Until the transaction commits,
                # concurrent callers continue to observe the prior fleet.
                replacement = State.from_document(parse(data))
                with self.server.lock:
                    self.server.store.replace(replacement)
                status, response = 204, b""
            else:
                with self.server.lock:
                    status, response = dispatch(self.server.store, self.command, self.path,
                                                self.headers, data)
        except Refusal as error:
            status, response = error.status, encode(error.body)
        except Exception:
            traceback.print_exc()
            status = 500
            response = encode({"error": {"code": "internal_error", "message": "Request failed"}})
        self.send_response(status)
        if status != 204:
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(response)))
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if response:
            self.wfile.write(response)

    do_GET = do_POST = handle_api


class Server(ThreadingHTTPServer):
    request_queue_size = 128


if __name__ == "__main__":
    journal = Journal(os.environ.get("DATA_DIR", "./data"))
    with Server(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Handler) as server:
        server.store = journal
        server.lock = threading.Lock()
        server.serve_forever()
