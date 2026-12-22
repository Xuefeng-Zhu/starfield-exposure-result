"""Input grammar and domain errors."""
import re
from functools import lru_cache


class Error(Exception):
    def __init__(self, code="validation_failed", status=422):
        self.status = status
        self.code = code

    def response(self):
        return self.status, {"error": {"code": self.code, "message": self.code.replace("_", " ")}}


def check(ok, code="validation_failed", status=422):
    if not ok:
        raise Error(code, status)


def fields(b, names):
    check(type(b) is dict and b.keys() == set(names.split()))


def integer(v, lo=0, hi=None):
    check(type(v) is int and lo <= v and (hi is None or v <= hi))


def name(v):
    check(isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", v))


def package(v):
    check(isinstance(v, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", v))


def token(v):
    check(isinstance(v, str) and v)


@lru_cache(8192)
def number(v):
    return tuple(map(int, v.split(".")))


def version(v):
    check(isinstance(v, str) and re.fullmatch(r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}", v))


def settings(b):
    if "criticality" in b:
        integer(b["criticality"], 1, 5)
    if "windows" in b:
        w = b["windows"]
        check(isinstance(w, list) and 1 <= len(w) <= 7)
        for d in w:
            integer(d, 0, 6)
        check(len(set(w)) == len(w))


def reset(b):
    fields(b, "teams deployments feed_token scanner_token ops_token")
    check(type(b["teams"]) is list and type(b["deployments"]) is list)
    tokens = [b[r + "_token"] for r in ("feed", "scanner", "ops")]
    teams, deployments = set(), set()
    for t in b["teams"]:
        fields(t, "team_id token")
        name(t["team_id"])
        check(t["team_id"] not in teams)
        teams.add(t["team_id"])
        tokens.append(t["token"])
    for v in tokens:
        token(v)
    check(len(tokens) == len(set(tokens)))
    for d in b["deployments"]:
        fields(d, "deployment_id team_id windows criticality")
        name(d["team_id"])
        name(d["deployment_id"])
        check(d["team_id"] in teams and d["deployment_id"] not in deployments)
        deployments.add(d["deployment_id"])
        settings(d)


def validate(op, b):
    check(type(b) is dict)
    integer(b.get("day"))
    if op == "tokens":
        token(b.get("token"))
        if "role" in b:
            fields(b, "day role token")
            check(b["role"] in ("feed", "scanner"))
        else:
            fields(b, "day team_id token")
            name(b["team_id"])
    elif op == "releases":
        fields(b, "package version day")
        package(b["package"])
        version(b["version"])
    elif op == "advisories":
        fields(b, "package advisory_id ranges severity likelihood day")
        name(b["advisory_id"])
        package(b["package"])
        integer(b["severity"], 0, 100)
        integer(b["likelihood"], 0, 1000)
        check(isinstance(b["ranges"], list) and 1 <= len(b["ranges"]) <= 10)
        for r in b["ranges"]:
            fields(r, "introduced fixed")
            lo, hi = r["introduced"], r["fixed"]
            if lo is not None:
                version(lo)
            if hi is not None:
                version(hi)
            check(lo is None or hi is None or number(lo) < number(hi))
    elif op == "exploited":
        fields(b, "day")
    elif op == "changes":
        check(len(b) > 1 and b.keys() <= {"day", "windows", "criticality"})
        settings(b)
    elif op == "scans":
        fields(b, "day packages")
        check(isinstance(b["packages"], list))
        seen = set()
        for p in b["packages"]:
            fields(p, "package version")
            package(p["package"])
            version(p["version"])
            check(p["package"] not in seen)
            seen.add(p["package"])
    elif op == "plans":
        fields(b, "day slots")
        integer(b["slots"], 0, 1000)
    else:
        raise Error()
