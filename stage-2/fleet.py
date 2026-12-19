"""Current fleet projection. Replaying the journal never runs the planner."""
from bisect import insort
from collections import defaultdict
from urllib.parse import parse_qs
import re

import policy
from contract import require, identifier, Error
from versions import key, ECOSYSTEMS


def identity(row):
    return row.get("ecosystem", "plain"), row["package"]


def release_key(row):
    eco, name = identity(row)
    return eco, name, key(eco, row["version"])


def delay(severity):
    return 7 if severity >= 90 else 30 if severity >= 70 else 90 if severity >= 40 else 180


def affected(v, ranges):
    return any((lo is None or v >= lo) and (hi is None or v < hi) for lo, hi in ranges)


def found(ok):
    require(ok, 404, "not_found")


class Fleet:
    def __init__(self, reset=None):
        self.day = 0
        self.tokens = {}
        self.callers = {}
        self.used = set()
        self.deployments = {}
        self.running = {}
        self.releases = {}
        self.published = {}
        self.yanked = set()
        self.freezes = defaultdict(list)
        self.advisories = {}
        self.by_package = defaultdict(dict)
        self.exposures = {}
        self.open_by_dep = defaultdict(dict)
        self.planned = set()
        self.summary = None
        if reset is not None:
            for role in ("feed", "scanner", "ops"):
                self.rotate((role, None), reset[role + "_token"])
            for team in reset["teams"]:
                self.rotate(("team", team["team_id"]), team["token"])
            for d in reset["deployments"]:
                dep = d["deployment_id"]
                self.deployments[dep] = dict(d, packages=[], last_scan_day=None)
                self.running[dep] = {}

    def rotate(self, caller, token):
        if caller in self.tokens:
            del self.callers[self.tokens[caller]]
        self.tokens[caller] = token
        self.callers[token] = caller
        self.used.add(token)

    def visible(self, dep, team):
        return dep in self.deployments and (team is None or self.deployments[dep]["team_id"] == team)

    def refresh(self, dep, aid, present, day):
        pair = dep, aid
        if present and pair not in self.exposures:
            fix = day + delay(self.advisories[aid]["severity"])
            self.exposures[pair] = fix
            self.open_by_dep[dep][aid] = day
        elif not present and pair in self.exposures:
            del self.exposures[pair]
            del self.open_by_dep[dep][aid]

    def scan(self, dep, packages, day):
        packages = [{"ecosystem": "plain", **p} for p in packages]
        running = {identity(p): p["version"] for p in packages}
        previous = self.running[dep]
        for pkg in running.keys() | previous.keys():
            if running.get(pkg) == previous.get(pkg):
                continue
            v = key(pkg[0], running[pkg]) if pkg in running else None
            for aid, ranges in self.by_package.get(pkg, {}).items():
                self.refresh(dep, aid, v is not None and affected(v, ranges), day)
        self.running[dep] = running
        self.deployments[dep].update(packages=sorted(packages, key=identity),
                                     last_scan_day=day)

    def publish(self, b):
        aid, pkg = b["advisory_id"], identity(b)
        a = dict(b, ecosystem=pkg[0], exploited_day=None)
        a["published_day"] = a.pop("day")
        ranges = [(key(pkg[0], r["introduced"]) if r["introduced"] else None,
                   key(pkg[0], r["fixed"]) if r["fixed"] else None) for r in a["ranges"]]
        self.by_package[pkg][aid] = ranges
        self.advisories[aid] = a
        for dep, running in self.running.items():
            if pkg in running and affected(key(pkg[0], running[pkg]), ranges):
                self.refresh(dep, aid, True, b["day"])
        return a

    def execute(self, action, obj, b, saved=None, team=None):
        day = b["day"]
        require(day >= self.day, 409, "stale_time")
        if action == "tokens":
            who = b.get("role", "team"), b.get("team_id")
            found(who in self.tokens)
            require(b["token"] not in self.used, 409, "token_taken")
            self.rotate(who, b["token"])
            response = 200, {"token": {k: v for k, v in b.items() if k != "token"}}
        elif action == "releases":
            pkg = identity(b)
            canonical = release_key(b)
            require(canonical not in self.published, 409, "already_released")
            self.published[canonical] = b["version"]
            insort(self.releases.setdefault(pkg, []), b["version"], key=lambda v: key(pkg[0], v))
            response = 201, {"release": dict(b, ecosystem=pkg[0])}
        elif action == "yanks":
            released = self.published.get(release_key(b))
            require(released is not None, 409, "unknown_release")
            pkg = identity(b)
            target = (*pkg, released)
            require(target not in self.yanked, 409, "already_yanked")
            self.yanked.add(target)
            response = 200, {"yank": dict(b, ecosystem=pkg[0], version=released)}
        elif action == "freezes":
            dep = b["deployment_id"]
            found(self.visible(dep, team))
            self.freezes[dep].append((b["from"], b["until"]))
            response = 201, {"freeze": b}
        elif action == "advisories":
            require(b["advisory_id"] not in self.advisories, 409, "already_exists")
            response = 201, {"advisory": self.publish(b)}
        elif action == "exploited":
            advisory = self.advisories[obj]
            require(advisory["exploited_day"] is None, 409, "already_exploited")
            advisory["exploited_day"] = day
            response = 200, {"advisory": advisory}
        elif action == "scans":
            require(all(release_key(p) in self.published for p in b["packages"]),
                    409, "unknown_release")
            self.scan(obj, b["packages"], day)
            response = 200, {"deployment": self.deployments[obj]}
        elif action == "changes":
            self.deployments[obj].update({k: v for k, v in b.items() if k != "day"})
            response = 200, {"deployment": self.deployments[obj]}
        elif action == "plans":
            require(day not in self.planned, 409, "already_planned")
            if saved is None:
                frozen = {dep for dep, periods in self.freezes.items()
                          if any(lo <= day <= hi for lo, hi in periods)}
                upgrades = policy.choose(day, b["slots"], self.deployments, self.releases,
                                         self.advisories, self.exposures, self.yanked, frozen)
                response = 201, {"plan": dict(b, upgrades=upgrades)}
            else:
                response = saved
            self.planned.add(day)
        else:
            raise Error(404, "not_found")
        self.day = day
        self.summary = None
        return response

    def totals(self):
        if self.summary is None:
            late = exploited = risk = 0
            for (dep, aid), fix in self.exposures.items():
                a = self.advisories[aid]
                x = a["exploited_day"] is not None
                overdue = self.day > fix
                late += overdue
                exploited += x
                risk += (self.deployments[dep]["criticality"] * a["severity"] *
                         (10 if x else 1) * (5 if overdue else 1))
            self.summary = dict(day=self.day, open_exposures=len(self.exposures),
                                overdue=late, exploited_open=exploited, risk=risk)
        return self.summary

    def page(self, team, query):
        params = parse_qs(query, keep_blank_values=True)
        require(all(len(v) == 1 for v in params.values()))
        target = params.get("deployment_id", [None])[0]
        if target is not None:
            found(self.visible(target, team))
        eco = params.get("ecosystem", [None])[0]
        require(eco is None or eco in ECOSYSTEMS)
        limit = params.get("limit", ["100"])[0]
        require(re.fullmatch("[0-9]+", limit) and 1 <= int(limit) <= 500)
        rows = []
        after = ("", "")
        if "after" in params:
            after = tuple(params["after"][0].split("/"))
            require(len(after) == 2)
            for value in after:
                identifier(value)
        for dep in sorted(self.deployments):
            if dep < after[0] or (target is not None and dep != target) or not self.visible(dep, team):
                continue
            for aid in sorted(self.open_by_dep.get(dep, ())):
                if (dep, aid) <= after:
                    continue
                if eco is not None and self.advisories[aid]["ecosystem"] != eco:
                    continue
                if len(rows) == int(limit):
                    return dict(exposures=rows, has_more=True)
                fix = self.exposures[dep, aid]
                a = self.advisories[aid]
                pkg = identity(a)
                rows.append(dict(deployment_id=dep, advisory_id=aid, ecosystem=pkg[0], package=pkg[1],
                                 version=self.running[dep][pkg], opened_day=self.open_by_dep[dep][aid],
                                 fix_by=fix, exploited=a["exploited_day"] is not None,
                                 overdue=self.day > fix))
        return dict(exposures=rows, has_more=False)
