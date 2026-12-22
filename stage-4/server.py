"""Only the projection and the journal share the critical section."""
import json
import os
from pathlib import Path
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, unquote, urlsplit

import rules
from rules import check, Error
from journal import Journal, encode


DASHBOARD = Path(__file__).with_name("dashboard.html").read_bytes()

ROLES = {
    "acceptances": ("ops", "team"), "amendments": ("feed",), "withdrawal": ("feed",),
    "yanks": ("feed",), "freezes": ("ops", "team"),
    "tokens": ("ops",), "releases": ("feed",), "advisories": ("feed",),
    "exploited": ("feed",), "scans": ("scanner",), "changes": ("ops",),
    "plans": ("ops",), "deployment": ("ops", "team"), "advisory": ("ops",),
    "summary": ("ops",), "exposures": ("ops", "team")
}


def route(method, path):
    parts = path.split("/")[1:]
    if method == "GET":
        if path in ("/summary", "/exposures"):
            return parts[0], None
        if len(parts) == 2 and parts[0] in ("advisories", "deployments"):
            return ("advisory" if parts[0] == "advisories" else "deployment"), parts[1]
    else:
        if path in ("/tokens", "/releases", "/advisories", "/plans", "/yanks", "/freezes", "/acceptances"):
            return parts[0], None
        if len(parts) == 3:
            group, target, op = parts
            if (group == "deployments" and op in ("scans", "changes")) or (
                    group == "advisories" and op in ("exploited", "amendments", "withdrawal")):
                return op, target
    raise Error("not_found", 404)


def unique(pairs):
    obj = dict(pairs)
    check(len(obj) == len(pairs))
    return obj


def parse(raw):
    try:
        return json.loads(raw.decode(), object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise Error()


def request(store, method, url, headers, raw):
    fleet = store.fleet
    u = urlsplit(url)
    path = unquote(u.path)
    if method == "GET":
        if path == "/dashboard":
            return 200, DASHBOARD
        if path == "/health":
            return 200, b'{"ok":true}'
        if path == "/_test/export":
            return 200, store.export()
    if method == "POST":
        if path == "/_test/reset":
            base = parse(raw)
            rules.reset(base)
            store.replace([encode(base)])
            return 204, b""
        if path == "/_test/import":
            store.load(parse(raw))
            return 204, b""
    auth = headers.get("Authorization", "")
    check(auth.startswith("Bearer ") and auth[7:] in fleet.tokens, "unauthenticated", 401)
    caller, team = fleet.tokens[auth[7:]]
    op, target = route(method, path)
    check(caller in ROLES[op], "forbidden", 403)
    missing = False
    if op in ("advisory", "exploited", "amendments", "withdrawal"):
        missing = target not in fleet.advisories
    elif op in ("deployment", "scans", "changes"):
        missing = target not in fleet.deployments
        if not missing:
            fleet.deployment(target, team)
    if method == "GET":
        check(not missing, "not_found", 404)
        query = unique(parse_qsl(u.query, keep_blank_values=True))
        if op == "deployment":
            answer = fleet.record(target, fleet.as_of(query))
        elif op == "advisory":
            answer = {"advisory": fleet.advisories[target]}
        elif op == "summary":
            answer = fleet.summary(*fleet.cutoffs(query))
        else:
            answer = fleet.exposures(query, team)
        return 200, encode(answer)
    try:
        b = parse(raw)
        rules.validate(op, b, fleet.advisories.get(target, {}).get("ecosystem"))
        key = headers.get("Idempotency-Key", "")
        check(1 <= len(key) <= 200)
    except Error:
        check(not missing, "not_found", 404)
        raise
    if op in ("freezes", "acceptances") and team is not None:
        target = team
        caller = "team:" + team
    return store.write(caller, key, path, op, target, b, missing)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def log_message(self, *args):
        pass

    def respond(self):
        try:
            size = int(self.headers.get("Content-Length", 0))
            check(size >= 0)
            raw = self.rfile.read(size)
            with self.server.lock:
                status, data = request(self.server.store, self.command, self.path, self.headers, raw)
        except (ValueError, Error) as exc:
            status, reply = (exc if isinstance(exc, Error) else Error()).response()
            data = encode(reply)
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8" if data is DASHBOARD else "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if data:
            self.wfile.write(data)

    do_POST = do_GET = respond


if __name__ == "__main__":
    store = Journal()
    ThreadingHTTPServer.request_queue_size = 128
    server = ThreadingHTTPServer(("0.0.0.0", int(os.getenv("PORT", "8080"))), Handler)
    server.store = store
    server.lock = threading.Lock()
    server.serve_forever()
