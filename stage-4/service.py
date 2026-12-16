from dataclasses import dataclass
from gzip import BadGzipFile
from hashlib import sha256
import re
import sqlite3
from tempfile import TemporaryDirectory
from threading import RLock
from urllib.parse import parse_qs, unquote, urlsplit
from zlib import error as CompressionError

from fleet import Fleet
from journal import Journal, read_transfer, transfer_entries
import validation as check


@dataclass(frozen=True)
class Endpoint:
    method: str
    pattern: re.Pattern
    action: str
    roles: tuple[str, ...]


def endpoint(method, pattern, action, *roles):
    return Endpoint(method, re.compile(pattern), action, roles)


ROUTES = (
    endpoint("POST", "/releases", "release", "feed"),
    endpoint("POST", "/yanks", "yank", "feed"),
    endpoint("POST", "/advisories", "advisory", "feed"),
    endpoint("POST", "/advisories/(?P<advisory>[^/]+)/exploited", "exploited", "feed"),
    endpoint("POST", "/advisories/(?P<advisory>[^/]+)/amendments", "amendment", "feed"),
    endpoint("POST", "/advisories/(?P<advisory>[^/]+)/withdrawal", "withdrawal", "feed"),
    endpoint("GET", "/advisories/(?P<advisory>[^/]+)", "read_advisory", "ops"),
    endpoint("POST", "/deployments/(?P<deployment>[^/]+)/scans", "scan", "scanner"),
    endpoint("POST", "/deployments/(?P<deployment>[^/]+)/changes", "change", "ops"),
    endpoint("GET", "/deployments/(?P<deployment>[^/]+)", "read_deployment", "team", "ops"),
    endpoint("POST", "/tokens", "token_change", "ops"),
    endpoint("POST", "/freezes", "freeze", "team", "ops"),
    endpoint("POST", "/acceptances", "acceptance", "team", "ops"),
    endpoint("POST", "/plans", "plan", "ops"),
    endpoint("GET", "/exposures", "read_exposures", "team", "ops"),
    endpoint("GET", "/summary", "read_summary", "ops"),
)


def find_route(method, path):
    for route in ROUTES:
        if route.method != method:
            continue
        match = route.pattern.fullmatch(path)
        if match:
            return route, match.groupdict()
    check.missing()


def require_role(route, caller):
    role = "team" if caller.startswith("team:") else caller
    if role not in route.roles:
        raise check.Fault(403, "forbidden", "This caller cannot use the endpoint.")


def require_target(fleet, params, caller):
    if "deployment" in params:
        target = params["deployment"]
        fleet.deployment(target, caller)
        return target
    if "advisory" in params:
        target = params["advisory"]
        fleet.advisory(target)
        return target
    return None


def authenticate(fleet, headers):
    header = headers.get("Authorization", "")
    scheme, _separator, token = header.partition(" ")
    caller = fleet.tokens.get(token) if scheme.lower() == "bearer" else None
    if caller is None:
        raise check.Fault(401, "unauthenticated", "A recognized bearer token is required.")
    return caller


def exposure_filters(fleet, caller, query):
    values = parse_qs(query, keep_blank_values=True)
    selected = values.get("deployment_id")
    deployment_id = selected[0] if selected else None
    if deployment_id is not None:
        fleet.deployment(deployment_id, caller)
    if values.keys() - {"deployment_id", "limit", "after", "ecosystem", "as_of", "known"} or any(
        len(items) != 1 for name, items in values.items() if name not in {"as_of", "known"}
    ):
        check.invalid("Invalid exposure query parameters.")
    size = values.get("limit", ["100"])[0]
    if not size.isascii() or not size.isdecimal():
        check.invalid("limit must be an integer from 1 to 500.")
    limit = int(size)
    check.integer(limit, "limit", 1, 500)
    cursor = None
    if "after" in values:
        left, separator, right = values["after"][0].partition("/")
        if not separator or not check.ID.fullmatch(left) or not check.ID.fullmatch(right):
            check.invalid("after must be a deployment ID, a slash, and an advisory ID.")
        cursor = (left, right)
    ecosystem = None
    if "ecosystem" in values:
        ecosystem = values["ecosystem"][0]
        check.ecosystem(ecosystem)
    as_of = history_day(fleet, values.get("as_of"))
    known = knowledge_day(fleet, as_of, values.get("known"))
    return deployment_id, limit, cursor, ecosystem, as_of, known


def history_day(fleet, values):
    if values is None:
        return None
    if len(values) != 1 or not values[0].isascii() or not values[0].isdecimal():
        check.invalid("as_of must be a day in the available history.")
    day = int(values[0])
    if not fleet.history_floor <= day <= fleet.day:
        check.invalid("as_of must be a day in the available history.")
    return day


def knowledge_day(fleet, as_of, values):
    if values is None:
        return None
    if as_of is None or len(values) != 1 or not values[0].isascii() or not values[0].isdecimal():
        check.invalid("known requires as_of and a day in the available knowledge history.")
    known = int(values[0])
    if not max(as_of, fleet.prior_floor) <= known <= fleet.day:
        check.invalid("known requires as_of and a day in the available knowledge history.")
    return known


def current_legacy_response(action, result, source_stage):
    """Convert a historical response for replay without changing its stored bytes."""
    if "error" in result:
        return result
    if action == "release" and source_stage < 3:
        record = result["release"]
        return {"release": dict(record, ecosystem=record.get("ecosystem", "plain"), requires=[])}
    if action in {"advisory", "exploited"}:
        record = result["advisory"]
        return {"advisory": dict(
            record, ecosystem=record.get("ecosystem", "plain"), amended_day=None, withdrawn_day=None,
        )}
    if source_stage >= 2:
        return result
    if action == "change":
        record = result["deployment"]
        packages = [dict(item, ecosystem="plain") for item in record["packages"]]
        return {"deployment": dict(record, packages=packages)}
    if action == "plan":
        record = result["plan"]
        upgrades = [dict(item, ecosystem="plain") for item in record["upgrades"]]
        return {"plan": dict(record, upgrades=upgrades)}
    return result


class ExposureService:
    def __init__(self, directory, policy, *, reference=False):
        self.journal = Journal(directory)
        self.lock = RLock()
        self.policy = policy
        self.reference = reference
        floor = self.journal.history_floor()
        self.fleet = Fleet(self.journal.seed(), record_history=False)
        for _caller, _key, path, body, _status, result, _source in self.journal.requests(successful=True):
            route, params = find_route("POST", path)
            target = params.get("deployment") or params.get("advisory")
            result_record = None
            if route.action in {"advisory", "exploited", "amendment", "withdrawal", "plan"}:
                result_record = check.decode(result, journal_record=True)
            body = check.decode(body, journal_record=True)
            self.apply_replayed(self.fleet, floor, route.action, target, body, result_record)
        if self.fleet.history is None:
            self.fleet.start_history(floor)
        self.fleet.prior_floor = self.journal.prior_floor()

    @staticmethod
    def apply_replayed(fleet, floor, action, target, body, response, *, scan_packages=None):
        if floor is not None and fleet.history is None and body["day"] > floor:
            fleet.start_history(floor)
        fleet.accept(action, target, body, response, scan_packages=scan_packages)

    def respond(self, method, url, headers, raw_body):
        try:
            split = urlsplit(url)
            path = unquote(split.path)
            if method == "GET" and path == "/health":
                return 200, b'{"status":"ok"}'
            if path.startswith("/_test/"):
                return self.test_endpoint(method, path, raw_body)
            with self.lock:
                route, params = find_route(method, path)
                caller = authenticate(self.fleet, headers)
                require_role(route, caller)
                target = require_target(self.fleet, params, caller)
                if method == "GET":
                    return 200, check.encode(self.read(route.action, target, caller, split.query))
                return self.mutate(route.action, path, target, caller, headers, check.decode(raw_body))
        except check.Fault as error:
            return error.status, check.encode(error.body)
        except ValueError:
            error = check.Fault(422, "validation_failed", "The request could not be parsed.")
            return error.status, check.encode(error.body)

    def read(self, action, target, caller, query):
        if action == "read_advisory":
            return {"advisory": self.fleet.advisory(target).record}
        if action == "read_deployment":
            day = history_day(self.fleet, parse_qs(query, keep_blank_values=True).get("as_of"))
            return {"deployment": self.fleet.deployment_record(target, caller, day)}
        if action == "read_summary":
            values = parse_qs(query, keep_blank_values=True)
            day = history_day(self.fleet, values.get("as_of"))
            return self.fleet.summary(day, knowledge_day(self.fleet, day, values.get("known")))
        filters = exposure_filters(self.fleet, caller, query)
        return self.fleet.list_exposures(caller, *filters)

    def mutate(self, action, path, target, caller, headers, body):
        ecosystem = self.fleet.advisories[target].record["ecosystem"] if action == "amendment" else None
        check.mutation(action, body, ecosystem=ecosystem)
        key = headers.get("Idempotency-Key")
        check.idempotency_key(key)
        encoded_body = check.encode(body)
        previous = self.journal.retry(caller, key)
        if previous is not None:
            previous_path, previous_body, status, response = previous
            if previous_path != path or previous_body != encoded_body:
                check.conflict("idempotency_key_reuse", "This key was already used for a different request.")
            return status, response
        try:
            status, result = self.fleet.propose(action, target, body, self.policy, self.reference, caller=caller)
        except check.Fault as error:
            status, result = error.status, error.body
        response = check.encode(result)
        self.journal.append(caller, key, path, encoded_body, status, response)
        if status in (200, 201):
            self.fleet.accept(action, target, body, result)
        return status, response

    def test_endpoint(self, method, path, raw_body):
        if method == "GET" and path == "/_test/export":
            with self.lock:
                return 200, self.journal.export()
        if method == "POST" and path == "/_test/reset":
            seed = check.decode(raw_body)
            check.reset(seed)
            fleet = Fleet(seed)
            self.replace_state(fleet, ())
            return 204, b""
        if method == "POST" and path == "/_test/import":
            self.import_state(check.decode(raw_body))
            return 204, b""
        check.missing()

    def import_state(self, body):
        stream, digest, format_stage = read_transfer(body)
        try:
            with stream:
                seed_line = stream.readline()
                seed = check.decode(seed_line)
                floor = None if format_stage == 2 else 0
                prior = None if format_stage == 3 else 0
                if format_stage >= 3:
                    fields = ("seed", "history_floor", "prior_floor") if format_stage == 4 else ("seed", "history_floor")
                    check.fields(seed, fields)
                    floor = seed["history_floor"]
                    check.integer(floor, "history_floor", 0)
                    if format_stage == 4:
                        prior = seed["prior_floor"]
                        check.integer(prior, "prior_floor", 0)
                    seed = seed["seed"]
                if seed is not None:
                    check.reset(seed)
                fleet = Fleet(seed, record_history=False)
                entries = transfer_entries(stream, sha256(seed_line), digest, format_stage)
                self.replace_state(fleet, self.import_entries(fleet, entries, floor, prior))
        except (check.Fault, sqlite3.IntegrityError, EOFError, BadGzipFile, OverflowError, CompressionError, KeyError, TypeError):
            check.invalid("The export contains an invalid request journal.")

    def replace_state(self, fleet, entries):
        with TemporaryDirectory(dir=self.journal.path.parent, prefix=".exposure-transfer-") as directory:
            prepared = Journal(directory)
            try:
                prepared.replace(fleet.seed, entries)
                prepared.set_history_floor(fleet.history_floor, fleet.prior_floor)
            finally:
                prepared.close()
            with self.lock:
                self.journal.activate(prepared.path)
                self.fleet = fleet

    def import_entries(self, fleet, entries, floor, prior):
        for entry in entries:
            caller, key, path, encoded_body, status, encoded_response, source_stage = entry
            body = check.decode(encoded_body, journal_record=True)
            if not isinstance(path, str) or not isinstance(caller, str) or caller not in fleet.callers:
                check.invalid("The journal contains an invalid caller or path.")
            route, params = find_route("POST", path)
            if source_stage == 1 and route.action in {"yank", "freeze"}:
                check.invalid("An earlier journal contains a newer action.")
            if source_stage < 4 and route.action in {"amendment", "withdrawal", "acceptance"}:
                check.invalid("An earlier journal contains a newer action.")
            require_role(route, caller)
            target = require_target(fleet, params, caller)
            check.idempotency_key(key)
            if source_stage < 3 and route.action == "release" and "requires" in body:
                check.invalid("An earlier journal contains release requirements.")
            if route.action == "scan" and status == 200:
                packages = check.scan(body, releases=fleet.releases)
                check.integer(body["day"], "day", 0)
                earliest = fleet.day - 14 if source_stage == 4 else fleet.day
                if body["day"] < earliest or not encoded_response.startswith(b'{"deployment":{"criticality":'):
                    check.invalid("The journal records an inconsistent scan.")
                # The transfer checksum covers the encoded reply. The scan
                # projection uses only its body, so keep the archived reply verbatim.
                self.apply_replayed(fleet, floor, "scan", target, body, None, scan_packages=packages)
                yield entry
                continue

            ecosystem = fleet.advisories[target].record["ecosystem"] if route.action == "amendment" else None
            check.mutation(route.action, body, ecosystem=ecosystem)
            response = check.decode(encoded_response, journal_record=True)
            if source_stage < 4:
                response = current_legacy_response(route.action, response, source_stage)
            # A recorded plan retains its output when transferred between policy modes.
            def recorded_policy(_day, slots, _candidates, *, reference):
                check.fields(response, ("plan",))
                check.fields(response["plan"], ("day", "slots", "upgrades"))
                upgrades = response["plan"]["upgrades"]
                check.array(upgrades, "upgrades")
                for upgrade in upgrades:
                    check.fields(upgrade, ("deployment_id", "ecosystem", "package", "version"))
                    check.record_id(upgrade["deployment_id"], "deployment_id")
                    check.ecosystem(upgrade["ecosystem"])
                    check.package(upgrade["package"])
                    check.version(upgrade["ecosystem"], upgrade["version"])
                return upgrades

            try:
                if route.action == "scan":
                    if source_stage < 4 and body["day"] < fleet.day:
                        check.conflict("stale_time", "The request day precedes the latest accepted day.")
                    if source_stage == 4 and prior is not None and body["day"] < prior:
                        check.conflict("stale_time", "The request day precedes the latest accepted day.")
                observed_status, observed_result = fleet.propose(
                    route.action, target, body, recorded_policy, self.reference, caller=caller,
                )
            except check.Fault as error:
                observed_status, observed_result = error.status, error.body
            if observed_status != status or observed_result != response:
                check.invalid("The journal records an inconsistent response.")
            if status in (200, 201):
                self.apply_replayed(fleet, floor, route.action, target, body, response)
            yield entry
        floor = fleet.day if floor is None else floor
        prior = fleet.day if prior is None else prior
        if floor > fleet.day or prior > fleet.day:
            check.invalid("The history floor is later than the latest accepted day.")
        if fleet.history is None:
            fleet.start_history(floor)
        fleet.prior_floor = prior
