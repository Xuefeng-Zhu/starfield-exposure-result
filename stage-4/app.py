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


DASHBOARD_HTML = '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n<title>Exposure dashboard</title>\n<style>\n  * { box-sizing: border-box; }\n  [hidden] { display: none !important; }\n  body { font-family: system-ui, sans-serif; margin: 1.5rem; line-height: 1.45; color: #14202b; }\n  h1 { font-size: 1.4rem; margin: 0 0 1rem; }\n  form.controls { display: flex; flex-wrap: wrap; gap: .75rem; align-items: end; margin-bottom: 1rem; }\n  .field { display: flex; flex-direction: column; gap: .25rem; }\n  label { font-weight: 600; font-size: .9rem; }\n  input, select, button { font: inherit; padding: .45rem .6rem; }\n  button { cursor: pointer; }\n  button:focus-visible, input:focus-visible, select:focus-visible { outline: 3px solid #1a73e8; outline-offset: 2px; }\n  #error { background: #fdecea; border: 1px solid #b3261e; color: #7a1712; padding: .75rem 1rem; border-radius: .5rem; margin-bottom: 1rem; }\n  #loading { color: #445; margin: .5rem 0; }\n  dl.summary { display: grid; grid-template-columns: repeat(5, minmax(8rem, 1fr)); gap: .75rem; margin: 0 0 1.25rem; }\n  dl.summary > div { background: #eef3f8; border-radius: .5rem; padding: .75rem; }\n  dl.summary dt { font-size: .8rem; text-transform: uppercase; letter-spacing: .04em; color: #46586a; }\n  dl.summary dd { margin: .25rem 0 0; font-size: 1.35rem; font-weight: 700; }\n  .exposure-row { display: grid; grid-template-columns: 2fr 1fr 1fr 1fr; gap: .75rem; padding: .6rem .75rem; border-bottom: 1px solid #d7e0ea; align-items: baseline; }\n  .exposure-row .pkg { font-weight: 600; }\n  @media (max-width: 640px) {\n    body { margin: 1rem; }\n    form.controls { flex-direction: column; align-items: stretch; }\n    dl.summary { grid-template-columns: 1fr 1fr; }\n    .exposure-row { grid-template-columns: 1fr 1fr; }\n  }\n</style>\n</head>\n<body>\n<header><h1>Exposure dashboard</h1></header>\n<main>\n  <form class="controls" id="controls">\n    <div class="field">\n      <label for="token">Ops token</label>\n      <input data-testid="dashboard-token" id="token" type="password" autocomplete="off" aria-label="Ops token">\n    </div>\n    <button data-testid="dashboard-open" id="openBtn" type="submit">Open</button>\n    <button data-testid="dashboard-refresh" id="refreshBtn" type="button">Refresh</button>\n    <div class="field">\n      <label for="eco">Ecosystem</label>\n      <select data-testid="exposures-ecosystem" id="eco" aria-label="Ecosystem filter">\n        <option value="">All ecosystems</option>\n        <option value="plain">plain</option>\n        <option value="wren">wren</option>\n        <option value="heron">heron</option>\n        <option value="crane">crane</option>\n      </select>\n    </div>\n  </form>\n  <p id="loading" data-testid="dashboard-loading" hidden aria-live="polite">Loading fleet…</p>\n  <div data-testid="dashboard-error" id="error" hidden role="alert"></div>\n  <section id="fleet" hidden aria-label="Fleet summary and exposures">\n    <dl class="summary">\n      <div><dt>Day</dt><dd data-testid="summary-day">-</dd></div>\n      <div><dt>Open exposures</dt><dd data-testid="summary-open-exposures">-</dd></div>\n      <div><dt>Overdue</dt><dd data-testid="summary-overdue">-</dd></div>\n      <div><dt>Exploited open</dt><dd data-testid="summary-exploited-open">-</dd></div>\n      <div><dt>Risk</dt><dd data-testid="summary-risk">-</dd></div>\n    </dl>\n    <p id="emptyMsg" hidden>No exposures match the current filter.</p>\n    <div data-testid="exposures" id="exposures"></div>\n  </section>\n</main>\n<script>\n(function () {\n  var tokenEl = document.getElementById(\'token\');\n  var ecoEl = document.getElementById(\'eco\');\n  var fleetEl = document.getElementById(\'fleet\');\n  var errorEl = document.getElementById(\'error\');\n  var loadingEl = document.getElementById(\'loading\');\n  var rowsEl = document.getElementById(\'exposures\');\n  var emptyEl = document.getElementById(\'emptyMsg\');\n  var loaded = false;\n\n  function setLoading(on) {\n    loadingEl.hidden = !on;\n    document.body.setAttribute(\'aria-busy\', on ? \'true\' : \'false\');\n  }\n\n  function showError(message) {\n    errorEl.textContent = message;\n    errorEl.hidden = false;\n    fleetEl.hidden = true;\n    rowsEl.textContent = \'\';\n    emptyEl.hidden = true;\n    loaded = false;\n  }\n\n  function authHeaders() {\n    return { \'Authorization\': \'Bearer \' + tokenEl.value };\n  }\n\n  function renderRows(list) {\n    rowsEl.textContent = \'\';\n    list.forEach(function (e) {\n      var base = \'exposure-\' + e.deployment_id + \'/\' + e.advisory_id;\n      var row = document.createElement(\'div\');\n      row.className = \'exposure-row\';\n      row.setAttribute(\'data-testid\', base);\n      var pkg = document.createElement(\'span\');\n      pkg.className = \'pkg\';\n      pkg.setAttribute(\'data-testid\', base + \'-package\');\n      pkg.textContent = e.ecosystem + \' \' + e.package;\n      var ver = document.createElement(\'span\');\n      ver.setAttribute(\'data-testid\', base + \'-version\');\n      ver.textContent = e.version;\n      var due = document.createElement(\'span\');\n      due.setAttribute(\'data-testid\', base + \'-due\');\n      due.textContent = String(e.fix_by);\n      var state = document.createElement(\'span\');\n      state.setAttribute(\'data-testid\', base + \'-state\');\n      state.textContent = e.exploited ? \'exploited\' : (e.overdue ? \'overdue\' : \'open\');\n      row.appendChild(pkg);\n      row.appendChild(ver);\n      row.appendChild(due);\n      row.appendChild(state);\n      rowsEl.appendChild(row);\n    });\n    emptyEl.hidden = list.length > 0;\n  }\n\n  function exposuresUrl() {\n    var eco = ecoEl.value;\n    return \'/exposures?limit=50\' + (eco ? \'&ecosystem=\' + encodeURIComponent(eco) : \'\');\n  }\n\n  async function loadFleet() {\n    setLoading(true);\n    try {\n      var sres = await fetch(\'/summary\', { headers: authHeaders() });\n      if (!sres.ok) {\n        throw new Error(sres.status === 401 || sres.status === 403\n          ? \'Invalid ops token: the fleet could not be read.\'\n          : \'The fleet could not be read (status \' + sres.status + \').\');\n      }\n      var summary = await sres.json();\n      var eres = await fetch(exposuresUrl(), { headers: authHeaders() });\n      if (!eres.ok) {\n        throw new Error(eres.status === 401 || eres.status === 403\n          ? \'Invalid ops token: the fleet could not be read.\'\n          : \'The exposures could not be read (status \' + eres.status + \').\');\n      }\n      var expData = await eres.json();\n      document.querySelector(\'[data-testid="summary-day"]\').textContent = String(summary.day);\n      document.querySelector(\'[data-testid="summary-open-exposures"]\').textContent = String(summary.open_exposures);\n      document.querySelector(\'[data-testid="summary-overdue"]\').textContent = String(summary.overdue);\n      document.querySelector(\'[data-testid="summary-exploited-open"]\').textContent = String(summary.exploited_open);\n      document.querySelector(\'[data-testid="summary-risk"]\').textContent = String(summary.risk);\n      renderRows(expData.exposures || []);\n      errorEl.hidden = true;\n      fleetEl.hidden = false;\n      loaded = true;\n    } catch (err) {\n      showError(err && err.message ? err.message : \'The fleet could not be read.\');\n    } finally {\n      setLoading(false);\n    }\n  }\n\n  async function loadExposuresOnly() {\n    if (!loaded) { return; }\n    setLoading(true);\n    try {\n      var eres = await fetch(exposuresUrl(), { headers: authHeaders() });\n      if (!eres.ok) {\n        throw new Error(eres.status === 401 || eres.status === 403\n          ? \'Invalid ops token: the fleet could not be read.\'\n          : \'The exposures could not be read (status \' + eres.status + \').\');\n      }\n      var expData = await eres.json();\n      renderRows(expData.exposures || []);\n    } catch (err) {\n      showError(err && err.message ? err.message : \'The exposures could not be read.\');\n    } finally {\n      setLoading(false);\n    }\n  }\n\n  document.getElementById(\'controls\').addEventListener(\'submit\', function (ev) {\n    ev.preventDefault();\n    loadFleet();\n  });\n  document.getElementById(\'refreshBtn\').addEventListener(\'click\', function () { loadFleet(); });\n  ecoEl.addEventListener(\'change\', function () { loadExposuresOnly(); });\n})();\n</script>\n</body>\n</html>\n'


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
        if method == "GET" and path == "/dashboard":
            payload = DASHBOARD_HTML.encode("utf-8")
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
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
