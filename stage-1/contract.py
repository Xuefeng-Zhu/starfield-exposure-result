"""Validation independent of current fleet state."""
import re
from functools import lru_cache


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


@lru_cache(maxsize=20000)
def version(v):
    return tuple(map(int, v.split(".")))


def check_version(v):
    string(v)
    require(re.fullmatch(r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}", v))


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


def validate(action, b):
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
    elif action == "releases":
        fields(b, "day package version")
        package(b["package"])
        check_version(b["version"])
    elif action == "advisories":
        fields(b, "day package severity likelihood ranges advisory_id")
        identifier(b["advisory_id"])
        package(b["package"])
        number(b["severity"], 0, 100)
        number(b["likelihood"], 0, 1000)
        require(type(b["ranges"]) is list and 1 <= len(b["ranges"]) <= 10)
        for r in b["ranges"]:
            fields(r, "introduced fixed")
            lo, hi = r["introduced"], r["fixed"]
            for bound in (lo, hi):
                if bound is not None:
                    check_version(bound)
            require(lo is None or hi is None or version(lo) < version(hi))
    elif action == "exploited":
        fields(b, "day")
    elif action == "scans":
        fields(b, "day packages")
        require(type(b["packages"]) is list)
        seen = set()
        for p in b["packages"]:
            fields(p, "package version")
            package(p["package"])
            check_version(p["version"])
            require(p["package"] not in seen)
            seen.add(p["package"])
    elif action == "changes":
        require(2 <= len(b) and b.keys() <= {"day", "windows", "criticality"})
        settings(b)
    elif action == "plans":
        fields(b, "day slots")
        number(b["slots"], 0, 1000)
