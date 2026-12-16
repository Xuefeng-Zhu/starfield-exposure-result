"""Wire grammar and validation. No state changes here."""
import json
import re
import sys
from versions import ECOSYSTEMS, version

sys.set_int_max_str_digits(0)  # Days are unbounded integers.
ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
# (path expression, operation, permitted roles)
ROUTES = {
    "GET": [
        (r"/deployments/([^/]+)", "deployment", ("team", "ops")),
        (r"/advisories/([^/]+)", "advisory", ("ops",)),
        (r"/exposures", "exposures", ("team", "ops")),
        (r"/summary", "summary", ("ops",)),
    ],
    "POST": [
        (r"/yanks", "yanks", ("feed",)),
        (r"/freezes", "freezes", ("team", "ops")),
        (r"/acceptances", "acceptances", ("team", "ops")),
        (r"/advisories/([^/]+)/amendments", "amendments", ("feed",)),
        (r"/advisories/([^/]+)/withdrawal", "withdrawal", ("feed",)),
        (r"/tokens", "tokens", ("ops",)),
        (r"/releases", "releases", ("feed",)),
        (r"/advisories", "advisories", ("feed",)),
        (r"/advisories/([^/]+)/exploited", "exploited", ("feed",)),
        (r"/deployments/([^/]+)/scans", "scans", ("scanner",)),
        (r"/deployments/([^/]+)/changes", "changes", ("ops",)),
        (r"/plans", "plans", ("ops",)),
    ],
}


class Failure(Exception):
    def __init__(self, status=422, code="validation_failed"):
        self.status = status
        self.code = code

    def response(self):
        return self.status, {"error": {"code": self.code, "message": self.code.replace("_", " ")}}


def require(ok):
    if not ok:
        raise Failure()


def route(method, path, role):
    for pattern, operation, roles in ROUTES[method]:
        match = re.fullmatch(pattern, path)
        if match:
            if role not in roles:
                raise Failure(403, "forbidden")
            return operation, match[1] if match.groups() else None
    raise Failure(404, "not_found")


def unique_object(items):
    obj = dict(items)
    require(len(obj) == len(items))
    return obj


def invalid_number(_):
    raise Failure()


def decode(raw):
    try:
        return json.loads(raw.decode(), object_pairs_hook=unique_object,
                          parse_constant=invalid_number)
    except (ValueError, RecursionError):
        raise Failure() from None


def fields(obj, required, optional=()):
    require(type(obj) is dict and set(required) <= obj.keys() <= set(required).union(optional))


def number(n, low=0, high=None):
    require(type(n) is int and low <= n and (high is None or n <= high))


def string(s, pattern=None):
    require(type(s) is str and s and (pattern.fullmatch(s) if pattern else s.isascii()
                                    or not re.search(r"[\ud800-\udfff]", s)))


def check_version(eco, s):
    require(type(s) is str)
    try:
        return version(eco, s)
    except ValueError:
        raise Failure() from None


def check_package(row):
    string(row["package"], NAME)
    eco = row.get("ecosystem", "plain")
    require(eco in ECOSYSTEMS)
    if "version" in row:
        check_version(eco, row["version"])
    return eco


def settings(row):
    if "criticality" in row:
        number(row["criticality"], 1, 5)
    if "windows" in row:
        windows = row["windows"]
        require(type(windows) is list and 1 <= len(windows) <= 7)
        for w in windows:
            number(w, 0, 6)
        require(len(set(windows)) == len(windows))


def reset(data):
    fields(data, ("teams", "deployments", "feed_token", "scanner_token", "ops_token"))
    require(type(data["teams"]) is list and type(data["deployments"]) is list)
    teams, deployments, tokens = set(), set(), set()

    def unique(value, seen, pattern=None):
        string(value, pattern)
        require(value not in seen)
        seen.add(value)

    for field in ("feed_token", "scanner_token", "ops_token"):
        unique(data[field], tokens)
    for t in data["teams"]:
        fields(t, ("team_id", "token"))
        unique(t["team_id"], teams, ID)
        unique(t["token"], tokens)
    for d in data["deployments"]:
        fields(d, ("deployment_id", "team_id", "criticality", "windows"))
        unique(d["deployment_id"], deployments, ID)
        string(d["team_id"], ID)
        require(d["team_id"] in teams)
        settings(d)


def check_range(eco, r):
    fields(r, ("introduced", "fixed"))
    a, z = r["introduced"], r["fixed"]
    if a is not None:
        check_version(eco, a)
    if z is not None:
        check_version(eco, z)
    require(a is None or z is None or version(eco, a) < version(eco, z))


def check_ranges(eco, ranges):
    require(type(ranges) is list and 1 <= len(ranges) <= 10)
    for r in ranges:
        if eco is None:
            # On a missing advisory the path error wins over validation.
            fields(r, ("introduced", "fixed"))
        else:
            check_range(eco, r)


def mutation(op, b, key, eco=None):
    require(type(b) is dict and "day" in b)
    number(b["day"])
    string(key)
    require(len(key) <= 200)
    if op in ("releases", "yanks"):
        optional = ("ecosystem", "requires") if op == "releases" else ("ecosystem",)
        fields(b, ("day", "version", "package"), optional)
        eco = check_package(b)
        dependencies = b.get("requires", [])
        require(type(dependencies) is list and len(dependencies) <= 10)
        seen = {b["package"]}
        for dep in dependencies:
            fields(dep, ("package", "range"))
            string(dep["package"], NAME)
            require(dep["package"] not in seen)
            seen.add(dep["package"])
            check_range(eco, dep["range"])
    elif op == "freezes":
        fields(b, ("day", "deployment_id", "from", "until"))
        string(b["deployment_id"], ID)
        number(b["from"], b["day"])
        number(b["until"], b["from"])
    elif op == "acceptances":
        fields(b, ("day", "deployment_id", "advisory_id", "until"))
        string(b["deployment_id"], ID)
        string(b["advisory_id"], ID)
        number(b["until"], b["day"])
    elif op == "amendments":
        fields(b, ("day",), ("ranges", "severity"))
        require(len(b) > 1)
        if "severity" in b:
            number(b["severity"], 0, 100)
        if "ranges" in b:
            check_ranges(eco, b["ranges"])
    elif op == "advisories":
        fields(b, ("day", "advisory_id", "package", "severity", "likelihood", "ranges"), ("ecosystem",))
        string(b["advisory_id"], ID)
        eco = check_package(b)
        number(b["severity"], 0, 100)
        number(b["likelihood"], 0, 1000)
        check_ranges(eco, b["ranges"])
    elif op == "withdrawal":
        fields(b, ("day",))
    elif op == "exploited":
        fields(b, ("day",), ("since",))
        number(b.get("since", b["day"]), 0, b["day"])
    elif op == "tokens":
        fields(b, ("day", "token"), ("role", "team_id"))
        string(b["token"])
        require(("role" in b) != ("team_id" in b))
        if "role" in b:
            require(b["role"] in ("feed", "scanner"))
        else:
            string(b["team_id"], ID)
    elif op == "scans":
        fields(b, ("day", "packages"))
        require(type(b["packages"]) is list)
        names = set()
        for row in b["packages"]:
            fields(row, ("package", "version"), ("ecosystem",))
            identity = check_package(row), row["package"]
            require(identity not in names)
            names.add(identity)
    elif op == "changes":
        fields(b, ("day",), ("windows", "criticality"))
        require(len(b) > 1)
        settings(b)
    elif op == "plans":
        fields(b, ("day", "slots"))
        number(b["slots"], 0, 1000)
    else:
        raise Failure()
