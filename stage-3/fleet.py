"""Current fleet projection. Replaying the journal never runs the planner."""
from bisect import insort
from collections import defaultdict
from urllib.parse import parse_qs
import re

import policy
from history import RiskLedger, Timeline, read_day, roots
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
        self.floor = 0
        self.requires = {}
        self.records = {}
        self.openings = {}
        self.risk = RiskLedger()
        self.advisory_ids = defaultdict(list)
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
        self.planned = set()
        if reset is not None:
            for role in ("feed", "scanner", "ops"):
                self.rotate((role, None), reset[role + "_token"])
            for team in reset["teams"]:
                self.rotate(("team", team["team_id"]), team["token"])
            for d in reset["deployments"]:
                dep = d["deployment_id"]
                self.deployments[dep] = dict(d, packages=[], last_scan_day=None)
                self.running[dep] = {}
                self.records[dep] = Timeline(self.deployments[dep])
                self.openings[dep] = Timeline({})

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
            self.openings[dep].writable(day)[aid] = day
        elif not present and pair in self.exposures:
            fix = self.exposures.pop(pair)
            del self.openings[dep].writable(day)[aid]
        else:
            return
        a = self.advisories[aid]
        sign = 1 if present else -1
        flagged = a["exploited_day"] is not None
        weight = self.deployments[dep]["criticality"] * a["severity"] * (10 if flagged else 1)
        self.risk.change(day, fix, sign * weight, sign, sign if flagged else 0)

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
        self.deployments[dep] = dict(self.deployments[dep], packages=sorted(packages, key=identity),
                                     last_scan_day=day)
        self.records[dep].record(day, self.deployments[dep])

    def publish(self, b):
        aid, pkg = b["advisory_id"], identity(b)
        a = dict(b, ecosystem=pkg[0], exploited_day=None)
        a["published_day"] = a.pop("day")
        ranges = [(key(pkg[0], r["introduced"]) if r["introduced"] else None,
                   key(pkg[0], r["fixed"]) if r["fixed"] else None) for r in a["ranges"]]
        self.by_package[pkg][aid] = ranges
        self.advisories[aid] = a
        insort(self.advisory_ids[None], aid)
        insort(self.advisory_ids[pkg[0]], aid)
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
            needs = b.get("requires", [])
            self.requires[(*pkg, b["version"])] = needs
            response = 201, {"release": dict(b, ecosystem=pkg[0], requires=needs)}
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
            for dep, deployment in self.deployments.items():
                fix = self.exposures.get((dep, obj))
                if fix is not None:
                    extra = 9 * deployment["criticality"] * advisory["severity"]
                    self.risk.change(day, fix, extra, flagged=1)
            response = 200, {"advisory": advisory}
        elif action == "scans":
            require(all(release_key(p) in self.published for p in b["packages"]),
                    409, "unknown_release")
            self.scan(obj, b["packages"], day)
            response = 200, {"deployment": self.deployments[obj]}
        elif action == "changes":
            changes = {k: v for k, v in b.items() if k != "day"}
            if "criticality" in b:
                delta = b["criticality"] - self.deployments[obj]["criticality"]
                for aid in self.openings[obj].at(day):
                    a = self.advisories[aid]
                    extra = delta * a["severity"] * (10 if a["exploited_day"] is not None else 1)
                    self.risk.change(day, self.exposures[obj, aid], extra)
            self.deployments[obj] = dict(self.deployments[obj], **changes)
            self.records[obj].record(day, self.deployments[obj])
            response = 200, {"deployment": self.deployments[obj]}
        elif action == "plans":
            require(day not in self.planned, 409, "already_planned")
            if saved is None:
                frozen = {dep for dep, periods in self.freezes.items()
                          if any(lo <= day <= hi for lo, hi in periods)}
                upgrades = policy.choose(day, b["slots"], self.deployments, self.releases,
                                         self.advisories, self.exposures, self.yanked, frozen,
                                         self.requires)
                response = 201, {"plan": dict(b, upgrades=upgrades)}
            else:
                response = saved
            self.planned.add(day)
        else:
            raise Error(404, "not_found")
        self.day = day
        return response

    def deployment(self, dep, query=""):
        day = read_day(query, self.floor, self.day)
        return self.records[dep].at(day)

    def totals(self, query=""):
        day = read_day(query, self.floor, self.day)
        return self.risk.totals(day)

    def page(self, team, query):
        params = parse_qs(query, keep_blank_values=True)
        require(all(len(v) == 1 for k, v in params.items() if k != "as_of"))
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
        day = read_day(params, self.floor, self.day)
        eligible = self.advisory_ids.get(eco, ())
        for dep in sorted(self.deployments):
            if dep < after[0] or (target is not None and dep != target) or not self.visible(dep, team):
                continue
            opened = self.openings[dep].at(day)
            via = None
            # Dense deployments can walk the pre-sorted ecosystem index.
            candidates = eligible if len(eligible) <= len(opened) else sorted(opened)
            for aid in candidates:
                if aid not in opened or (dep, aid) <= after:
                    continue
                if eco is not None and self.advisories[aid]["ecosystem"] != eco:
                    continue
                if len(rows) == int(limit):
                    return dict(exposures=rows, has_more=True)
                if via is None:
                    packages = self.records[dep].at(day)["packages"]
                    running = {identity(p): p["version"] for p in packages}
                    via = roots(running, self.published, self.requires)
                a = self.advisories[aid]
                pkg = identity(a)
                fix = opened[aid] + delay(a["severity"])
                flag = a["exploited_day"]
                rows.append(dict(deployment_id=dep, advisory_id=aid, ecosystem=pkg[0], package=pkg[1],
                                 version=running[pkg], via=via[pkg], opened_day=opened[aid],
                                 fix_by=fix, exploited=flag is not None and flag <= day,
                                 overdue=day > fix))
        return dict(exposures=rows, has_more=False)
