"""Input grammar and domain errors."""
import re
from versions import ECOSYSTEMS, number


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


def identity(row, names):
    check(isinstance(row, dict))
    fields(row, names + (" ecosystem" if "ecosystem" in row else ""))
    eco = row.get("ecosystem", "plain")
    check(eco in ECOSYSTEMS)
    package(row["package"])
    return eco, row["package"]


def version(eco, v):
    check(isinstance(v, str))
    try:
        return number(eco, v)
    except ValueError:
        raise Error()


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


def interval(eco, r):
    fields(r, "introduced fixed")
    lo, hi = r["introduced"], r["fixed"]
    if lo is not None:
        lo = version(eco, lo)
    if hi is not None:
        hi = version(eco, hi)
    check(lo is None or hi is None or lo < hi)


def validate(op, b, eco=None):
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
    elif op in ("releases", "yanks"):
        extra = " requires" if op == "releases" and "requires" in b else ""
        eco, own = identity(b, "package version day" + extra)
        version(eco, b["version"])
        reqs = b.get("requires", [])
        check(type(reqs) is list and len(reqs) <= 10)
        seen = {own}
        for req in reqs:
            fields(req, "package range")
            package(req["package"])
            check(req["package"] not in seen)
            seen.add(req["package"])
            interval(eco, req["range"])
    elif op == "freezes":
        fields(b, "deployment_id from until day")
        name(b["deployment_id"])
        integer(b["from"], b["day"])
        integer(b["until"], b["from"])
    elif op == "advisories":
        eco, _ = identity(b, "package advisory_id ranges severity likelihood day")
        name(b["advisory_id"])
        integer(b["severity"], 0, 100)
        integer(b["likelihood"], 0, 1000)
        check(isinstance(b["ranges"], list) and 1 <= len(b["ranges"]) <= 10)
        for r in b["ranges"]:
            interval(eco, r)
    elif op == "acceptances":
        fields(b, "day deployment_id advisory_id until")
        name(b["deployment_id"])
        name(b["advisory_id"])
        integer(b["until"], b["day"])
    elif op == "amendments":
        check(len(b) > 1 and b.keys() <= {"day", "severity", "ranges"})
        if "severity" in b:
            integer(b["severity"], 0, 100)
        if "ranges" in b:
            check(type(b["ranges"]) is list and 1 <= len(b["ranges"]) <= 10)
            for r in b["ranges"]:
                if eco is not None:
                    interval(eco, r)
    elif op == "exploited":
        fields(b, "day since" if "since" in b else "day")
        integer(b.get("since", b["day"]), 0, b["day"])
    elif op == "withdrawal":
        fields(b, "day")
    elif op == "changes":
        check(len(b) > 1 and b.keys() <= {"day", "windows", "criticality"})
        settings(b)
    elif op == "scans":
        fields(b, "day packages")
        check(isinstance(b["packages"], list))
        seen = set()
        for p in b["packages"]:
            pkg = identity(p, "package version")
            version(pkg[0], p["version"])
            check(pkg not in seen)
            seen.add(pkg)
    elif op == "plans":
        fields(b, "day slots")
        integer(b["slots"], 0, 1000)
    else:
        raise Error()
