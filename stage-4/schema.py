"""Wire format checks. Every domain mutation starts with a validated body."""
import hashlib
import json
import re
from versions import key, version, ECOSYSTEMS

ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
PACKAGE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")


class Problem(Exception):
    def __init__(self, status=422, code="validation_failed"):
        self.status = status
        self.body = {"error": {"code": code, "message": code.replace("_", " ")}}


def require(ok):
    if not ok:
        raise Problem()


def unique_object(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def parse(data):
    try:
        return json.loads(data.decode(), object_pairs_hook=unique_object,
                          parse_constant=lambda _: require(False))
    except (ValueError, RecursionError):
        raise Problem() from None


def encode(obj):
    return json.dumps(obj, separators=(",", ":"), sort_keys=True).encode()


def fields(obj, mandatory, optional=""):
    require(type(obj) is dict)
    names = set(mandatory.split())
    require(names <= obj.keys() <= names.union(optional.split()))


def number(n, low=0, high=None):
    require(type(n) is int and n >= low and (high is None or n <= high))


def array(items, low=0, high=None):
    require(type(items) is list)
    number(len(items), low, high)


def name(value, pattern=ID):
    require(type(value) is str and pattern.fullmatch(value))


def package(row):
    name(row["package"], PACKAGE)
    eco, _ = key(row)
    require(eco in ECOSYSTEMS)
    return eco


def valid_version(eco, v):
    require(type(v) is str)
    try:
        return version(eco, v)
    except ValueError:
        raise Problem() from None


def secret(token):
    require(type(token) is str and token)
    try:
        return hashlib.sha256(token.encode()).hexdigest()
    except UnicodeError:
        raise Problem() from None


def settings(row):
    if "criticality" in row:
        number(row["criticality"], 1, 5)
    if "windows" in row:
        days = row["windows"]
        array(days, 1, 7)
        for day in days:
            number(day, 0, 6)
        require(len(set(days)) == len(days))


def reset(body, restoring=False):
    fields(body, "teams deployments feed_token scanner_token ops_token")
    array(body["teams"])
    array(body["deployments"])
    tokens, teams, deployments = set(), set(), set()

    def add(row, key):
        if not restoring:
            row[key] = secret(row[key])
        name(row[key], re.compile("[0-9a-f]{64}"))
        require(row[key] not in tokens)
        tokens.add(row[key])

    for role in ("feed", "scanner", "ops"):
        add(body, role + "_token")
    for team in body["teams"]:
        fields(team, "team_id token")
        name(team["team_id"])
        require(team["team_id"] not in teams)
        teams.add(team["team_id"])
        add(team, "token")
    for row in body["deployments"]:
        fields(row, "deployment_id team_id criticality windows")
        name(row["team_id"])
        name(row["deployment_id"])
        require(row["team_id"] in teams and row["deployment_id"] not in deployments)
        deployments.add(row["deployment_id"])
        settings(row)


def bounds(eco, span):
    fields(span, "introduced fixed")
    lo, hi = span["introduced"], span["fixed"]
    lower = None if lo is None else valid_version(eco, lo)
    upper = None if hi is None else valid_version(eco, hi)
    require(lower is None or upper is None or lower < upper)
    return lower, upper


def ranges(eco, spans):
    array(spans, 1, 10)
    for span in spans:
        bounds(eco, span)


def validate(action, body, restoring=False, advisory=None):
    require(type(body) is dict)
    number(body.get("day"))
    if action in ("releases", "yanks"):
        fields(body, "package version day", "ecosystem requires" if action == "releases" else "ecosystem")
        eco = package(body)
        valid_version(eco, body["version"])
        if "requires" in body:
            array(body["requires"], 0, 10)
            names = {body["package"]}
            for requirement in body["requires"]:
                fields(requirement, "package range")
                dep = requirement["package"]
                name(dep, PACKAGE)
                require(dep not in names)
                names.add(dep)
                bounds(eco, requirement["range"])
    elif action == "advisories":
        fields(body, "package advisory_id ranges severity likelihood day", "ecosystem")
        eco = package(body)
        name(body["advisory_id"])
        number(body["severity"], 0, 100)
        number(body["likelihood"], 0, 1000)
        ranges(eco, body["ranges"])
    elif action == "amendments":
        fields(body, "day", "ranges severity")
        require(len(body) > 1)
        if "severity" in body:
            number(body["severity"], 0, 100)
        if "ranges" in body:
            ranges(advisory["ecosystem"], body["ranges"])
    elif action == "withdrawal":
        fields(body, "day")
    elif action == "exploited":
        fields(body, "day", "since")
        if "since" in body:
            number(body["since"], 0, body["day"])
    elif action == "acceptances":
        fields(body, "day deployment_id advisory_id until")
        name(body["deployment_id"])
        name(body["advisory_id"])
        number(body["until"], body["day"])
    elif action == "scans":
        fields(body, "day packages")
        array(body["packages"])
        seen = set()
        for item in body["packages"]:
            fields(item, "package version", "ecosystem")
            valid_version(package(item), item["version"])
            require(key(item) not in seen)
            seen.add(key(item))
    elif action == "freezes":
        fields(body, "day deployment_id from until")
        name(body["deployment_id"])
        number(body["from"], body["day"])
        number(body["until"], body["from"])
    elif action == "changes":
        fields(body, "day", "criticality windows")
        require(len(body) > 1)
        settings(body)
    elif action == "tokens":
        fields(body, "token day", "role team_id")
        require(len(body) == 3)
        if "team_id" in body:
            name(body["team_id"])
        else:
            require(body["role"] in ("feed", "scanner"))
        if not restoring:
            body["token"] = secret(body["token"])
        name(body["token"], re.compile("[0-9a-f]{64}"))
    elif action == "plans":
        fields(body, "day slots")
        number(body["slots"], 0, 1000)
    else:
        raise Problem()
