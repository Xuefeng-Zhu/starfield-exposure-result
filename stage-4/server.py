"""HTTP boundary. Linearize requests from credential checks through durable commit."""
import json
import os
from pathlib import Path
import threading
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import unquote, urlsplit

from contract import Error, require, validate, reset
from fleet import found
from journal import Journal, State, encode

DASHBOARD = Path(__file__).with_name("dashboard.html").read_bytes()
FEED_UPDATES = ("exploited", "amendments", "withdrawal")
WRITES = {"acceptances": ("team", "ops"), "amendments": "feed", "withdrawal": "feed",
          "yanks": "feed", "freezes": ("team", "ops"),
          "tokens": "ops", "releases": "feed", "advisories": "feed", "exploited": "feed",
          "changes": "ops", "scans": "scanner", "plans": "ops"}
READS = {"deployments": ("ops", "team"), "advisories": ("ops",), "exposures": ("ops", "team"),
         "summary": ("ops",)}


def decode(raw):
    try:
        data = json.loads(raw)
        require(type(data) is dict)
        encode(data)
        return data
    except (ValueError, RecursionError, UnicodeError):
        raise Error(422, "validation_failed")


def route(method, path):
    parts = path.split("/")[1:]
    if len(parts) == 1:
        if parts[0] in (("tokens", "releases", "advisories", "plans", "yanks", "freezes", "acceptances") if method == "POST"
                        else ("summary", "exposures")):
            return parts[0], None
    if method == "GET" and len(parts) == 2 and parts[0] in ("advisories", "deployments"):
        return parts[0], parts[1]
    if method == "POST" and len(parts) == 3:
        if ((parts[0] == "advisories" and parts[2] in FEED_UPDATES)
                or (parts[0] == "deployments" and parts[2] in ("scans", "changes"))):
            return parts[2], parts[1]
    raise Error(404, "not_found")


def process(method, target, headers, raw):
    url = urlsplit(target)
    path = unquote(url.path)
    if method == "GET":
        if path == "/health":
            return 200, {"ready": True}
        if path == "/_test/export":
            return 200, journal.export()
    if method == "POST" and path in ("/_test/reset", "/_test/import"):
        body = decode(raw)
        if path == "/_test/reset":
            reset(body)
            journal.replace(State(body), [encode(body)])
        else:
            journal.restore(body)
        return 204, None

    fleet = journal.current.fleet
    scheme, _, token = headers.get("Authorization", "").partition(" ")
    require(scheme.lower() == "bearer" and token in fleet.callers, 401, "unauthenticated")
    caller = fleet.callers[token]
    role, team = caller
    action, obj = route(method, path)
    write = method == "POST"
    key = headers.get("Idempotency-Key", "")
    valid_key = write and 1 <= len(key) <= 200 and len(headers.get_all("Idempotency-Key")) == 1
    previous = journal.lookup(caller, key) if valid_key else None
    b = None
    try:
        roles = WRITES[action] if write else READS[action]
        allowed = role == roles if isinstance(roles, str) else role in roles
        require(allowed, 403, "forbidden")
        if obj is not None:
            if action == "advisories" or action in FEED_UPDATES:
                found(obj in fleet.advisories)
            else:
                found(fleet.visible(obj, team))
        if not write:
            if action == "summary":
                return 200, fleet.totals(url.query)
            if action == "exposures":
                return 200, fleet.page(team, url.query)
            if action == "advisories":
                return 200, {"advisory": fleet.advisories[obj]}
            return 200, {"deployment": fleet.deployment(obj, url.query)}

        require(valid_key)
        b = decode(raw)
        validate(action, b, fleet.advisories[obj]["ecosystem"] if action == "amendments" else None)
        if previous is not None:
            old_path, old_body, status, data = previous
            require(old_path == path and old_body == encode(b),
                    409, "idempotency_key_reuse")
            return status, data
        response = fleet.execute(action, obj, b, team=team)
    except Error as e:
        response = e.response
        if valid_key and b is None:
            try:
                b = decode(raw)
            except Error:
                pass
    if valid_key and previous is None:
        journal.append(caller, key, path, action, obj, b, *response)
    return response


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def log_message(self, *args):
        pass

    def handle_request(self):
        if self.command == "GET" and self.path.split("?")[0] == "/dashboard":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(DASHBOARD)))
            self.end_headers()
            self.wfile.write(DASHBOARD)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size < 0:
                raise ValueError
            raw = self.rfile.read(size)
            with lock:
                status, body = process(self.command, self.path, self.headers, raw)
                data = body if isinstance(body, bytes) else encode(body)
                if status == 204:
                    data = b""
        except Error as exc:
            status, body = exc.response
            data = encode(body)
        except (ValueError, OverflowError, RecursionError):
            status, body = Error(422, "validation_failed").response
            data = encode(body)
            self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = handle_request


if __name__ == "__main__":
    journal = Journal()
    lock = threading.Lock()
    ThreadingHTTPServer.request_queue_size = 128
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Handler).serve_forever()
