"""Validation independent of current fleet state."""
import re
from versions import key, ECOSYSTEMS


class Error(Exception):
    def __init__(self, status, code):
        self.response = status, {"error": {"code": code, "message": code.replace("_", " ")}}


def require(ok, status=422, code="validation_failed"):
    if not ok:
        raise Error(status, code)


def fields(obj, names):
    require(type(obj) is dict and obj.keys() == set(names.split()))


def number(n, low=0, high=None):
    require(type(n) is int and n >= low and (high is None or n <= high))


def string(value):
    require(type(value) is str and value)


def identifier(value):
    string(value)
    require(re.fullmatch(r"[a-zA-Z0-9_.:-]{1,64}", value))


def package(value):
    string(value)
    require(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", value))


def package_fields(obj, names):
    fields(obj, names + (" ecosystem" if type(obj) is dict and "ecosystem" in obj else ""))
    package(obj["package"])
    eco = obj.get("ecosystem", "plain")
    require(eco in ECOSYSTEMS)
    return eco


def check_version(eco, text):
    string(text)
    try:
        return key(eco, text)
    except ValueError:
        raise Error(422, "validation_failed")


def settings(obj):
    if "criticality" in obj:
        number(obj["criticality"], 1, 5)
    if "windows" in obj:
        w = obj["windows"]
        require(type(w) is list and w)
        for day in w:
            number(day, 0, 6)
        require(len(set(w)) == len(w))


def reset(b):
    fields(b, "teams deployments feed_token scanner_token ops_token")
    require(type(b["teams"]) is list and type(b["deployments"]) is list)
    tokens = [b[r + "_token"] for r in ("feed", "scanner", "ops")]
    teams, deps = set(), set()
    for t in b["teams"]:
        fields(t, "team_id token")
        identifier(t["team_id"])
        require(t["team_id"] not in teams)
        teams.add(t["team_id"])
        tokens.append(t["token"])
    for token in tokens:
        string(token)
    require(len(tokens) == len(set(tokens)))
    for d in b["deployments"]:
        fields(d, "deployment_id team_id windows criticality")
        identifier(d["team_id"])
        identifier(d["deployment_id"])
        require(d["team_id"] in teams and d["deployment_id"] not in deps)
        deps.add(d["deployment_id"])
        settings(d)


def bounds(eco, r):
    fields(r, "introduced fixed")
    lo, hi = r["introduced"], r["fixed"]
    start = check_version(eco, lo) if lo is not None else None
    end = check_version(eco, hi) if hi is not None else None
    require(start is None or end is None or start < end)


def validate(action, b, ecosystem=None):
    require(type(b) is dict and "day" in b)
    number(b["day"])
    if action == "tokens":
        string(b.get("token"))
        if "role" in b:
            fields(b, "day role token")
            require(b["role"] in ("feed", "scanner"))
        else:
            fields(b, "day team_id token")
            identifier(b["team_id"])
    elif action in ("releases", "yanks"):
        extra = " requires" if action == "releases" and "requires" in b else ""
        eco = package_fields(b, "day package version" + extra)
        check_version(eco, b["version"])
        needs = b.get("requires", [])
        require(type(needs) is list and len(needs) <= 10)
        seen = {b["package"]}
        for item in needs:
            fields(item, "package range")
            package(item["package"])
            require(item["package"] not in seen)
            seen.add(item["package"])
            bounds(eco, item["range"])
    elif action == "freezes":
        fields(b, "day deployment_id from until")
        identifier(b["deployment_id"])
        number(b["from"], b["day"])
        number(b["until"], b["from"])
    elif action == "advisories":
        eco = package_fields(b, "day package severity likelihood ranges advisory_id")
        identifier(b["advisory_id"])
        number(b["severity"], 0, 100)
        number(b["likelihood"], 0, 1000)
        require(type(b["ranges"]) is list and 1 <= len(b["ranges"]) <= 10)
        for r in b["ranges"]:
            bounds(eco, r)
    elif action == "amendments":
        require(len(b) > 1 and b.keys() <= {"day", "severity", "ranges"})
        if "severity" in b:
            number(b["severity"], 0, 100)
        if "ranges" in b:
            require(type(b["ranges"]) is list and 1 <= len(b["ranges"]) <= 10)
            for r in b["ranges"]:
                bounds(ecosystem, r)
    elif action == "withdrawal":
        fields(b, "day")
    elif action == "exploited":
        fields(b, "day since" if "since" in b else "day")
        number(b.get("since", b["day"]), 0, b["day"])
    elif action == "acceptances":
        fields(b, "day deployment_id advisory_id until")
        identifier(b["deployment_id"])
        identifier(b["advisory_id"])
        number(b["until"], b["day"])
    elif action == "scans":
        fields(b, "day packages")
        require(type(b["packages"]) is list)
        seen = set()
        for p in b["packages"]:
            eco = package_fields(p, "package version")
            check_version(eco, p["version"])
            pair = eco, p["package"]
            require(pair not in seen)
            seen.add(pair)
    elif action == "changes":
        require(2 <= len(b) and b.keys() <= {"day", "windows", "criticality"})
        settings(b)
    elif action == "plans":
        fields(b, "day slots")
        number(b["slots"], 0, 1000)
