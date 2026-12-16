"""Materialised fleet state. Only successful commands mutate this projection."""

from bisect import insort
from collections import defaultdict
from functools import lru_cache

import policy
from dependencies import origins
from history import History
from validation import package_id, pagination, require
from versions import ECOSYSTEMS, version_key


def contains(advisory, version):
    eco = advisory["ecosystem"]
    v = version_key(eco, version)
    return any((r["introduced"] is None or version_key(eco, r["introduced"]) <= v)
               and (r["fixed"] is None or v < version_key(eco, r["fixed"]))
               for r in advisory["ranges"])


def explicit(item):
    # Read old journal commands with implicit plain without modifying the
    # canonical request or the original serialized idempotent response.
    return {"ecosystem": "plain", **item}


@lru_cache(maxsize=32768)
def scanned_package(eco, name, version):
    # Immutable by convention. Repeated scans share identical package records.
    return dict(ecosystem=eco, package=name, version=version)


class Fleet:
    def __init__(self, reset=None):
        self.day = 0
        self.tokens = {}
        self.deployments = {}
        if reset is not None:
            for role in ("feed", "scanner", "ops"):
                self.tokens[(role, None)] = reset[role + "_token"]
            for team in reset["teams"]:
                self.tokens[("team", team["team_id"])] = team["token"]
            for dep in reset["deployments"]:
                self.deployments[dep["deployment_id"]] = dict(dep, packages=[], last_scan_day=None)
        self.callers = {token: caller for caller, token in self.tokens.items()}
        self.used = set(self.callers)
        self.releases = defaultdict(list)
        self.released = {}
        self.requirements = {}
        self.freezes = defaultdict(list)
        self.advisories = {}
        self.by_package = defaultdict(list)
        self.affected = defaultdict(dict)
        self.installed = {d: {} for d in self.deployments}
        self.active = {d: {} for d in self.deployments}
        self.opened = {}
        self.planned = set()
        self.history = History(self.deployments)

    def check_path(self, resource, name, caller):
        if resource == "deployments":
            dep = self.deployments.get(name)
            require(dep and (caller[0] != "team" or dep["team_id"] == caller[1]), 404, "not_found")
        elif resource == "advisories":
            require(name in self.advisories, 404, "not_found")

    def rotate(self, body):
        target = (body.get("role", "team"), body.get("team_id"))
        require(target in self.tokens, 404, "not_found")
        new = body["token"]
        require(new not in self.used, 409, "token_taken")
        del self.callers[self.tokens[target]]
        self.used.add(new)
        self.callers[new] = target
        self.tokens[target] = new
        return {"token": {k: v for k, v in body.items() if k != "token"}}

    def release(self, body):
        package, version = package_id(body), body["version"]
        identity = package, version_key(package[0], version)
        require(identity not in self.released, 409, "already_released")
        self.released[identity] = version
        requires = body.get("requires", [])
        self.requirements[(*package, identity[1])] = requires
        insort(self.releases[package], version, key=lambda text: version_key(package[0], text))
        return {"release": dict(explicit(body), requires=requires)}

    def yank(self, body):
        package = package_id(body)
        original = self.released.get((package, version_key(package[0], body["version"])))
        require(original is not None, 409, "unknown_release")
        require(original in self.releases[package], 409, "already_yanked")
        self.releases[package].remove(original)
        return {"yank": dict(explicit(body), version=original)}

    def choose(self, day, slots):
        frozen = {name for name, periods in self.freezes.items()
                  if any(start <= day <= end for start, end in periods)}
        deployments, opened = self.deployments, self.opened
        if frozen:
            deployments = {name: d for name, d in deployments.items() if name not in frozen}
            opened = {k: v for k, v in opened.items() if k[0] not in frozen}
        return policy.choose(day, slots, deployments, self.advisories, self.releases, opened,
                             self.requirements)

    def matches(self, package, version):
        cache = self.affected[package]
        if version not in cache:
            cache[version] = {a["advisory_id"] for a in self.by_package[package]
                              if version is not None and contains(a, version)}
        return cache[version]

    def transition(self, dep, adj, day, opening):
        active = self.active[dep] = self.history.change_openings(dep, day)
        if opening:
            opened = active[adj] = self.opened[dep, adj] = day
        else:
            opened = active.pop(adj)
            del self.opened[dep, adj]
        advisory = self.advisories[adj]
        severity = advisory["severity"]
        flagged = advisory["exploited_day"] is not None
        sign = 1 if opening else -1
        base = self.deployments[dep]["criticality"] * severity * (10 if flagged else 1)
        self.history.adjust(day, policy.fix_by(opened, severity), sign * base, sign, sign * flagged)

    def publish(self, body):
        adj = body["advisory_id"]
        require(adj not in self.advisories, 409, "already_exists")
        advisory = dict(explicit(body), exploited_day=None)
        advisory["published_day"] = advisory.pop("day")
        self.advisories[adj] = advisory
        package = package_id(body)
        self.by_package[package].append(advisory)
        self.affected.pop(package, None)
        for dep, installed in self.installed.items():
            if package in installed and contains(advisory, installed[package]):
                self.transition(dep, adj, body["day"], True)
        return {"advisory": advisory}

    def scan(self, name, body):
        now = {package_id(item): item["version"] for item in body["packages"]}
        require(all((pkg, version_key(pkg[0], v)) in self.released for pkg, v in now.items()),
                409, "unknown_release")
        previous = self.installed[name]
        for package in previous.keys() | now.keys():
            if previous.get(package) == now.get(package) or package not in self.by_package:
                continue
            before = self.matches(package, previous.get(package))
            after = self.matches(package, now.get(package))
            # Only transitions change the open day. One exposure may span
            # several versions, even across disjoint ranges of one advisory.
            for adj in before - after:
                self.transition(name, adj, body["day"], False)
            for adj in after - before:
                self.transition(name, adj, body["day"], True)
        self.installed[name] = now
        dep = self.deployments[name]
        dep["packages"] = [scanned_package(*pkg, now[pkg]) for pkg in sorted(now)]
        dep["last_scan_day"] = body["day"]
        self.history.save(body["day"], dep)
        return {"deployment": dep}

    def flag(self, name, day):
        advisory = self.advisories[name]
        require(advisory["exploited_day"] is None, 409, "already_exploited")
        advisory["exploited_day"] = day
        severity = advisory["severity"]
        for dep, active in self.active.items():
            if name in active:
                due = policy.fix_by(active[name], severity)
                self.history.adjust(day, due, 9 * severity * self.deployments[dep]["criticality"],
                                    flags=1)
        return {"advisory": advisory}

    def change(self, name, body):
        dep = self.deployments[name]
        old = dep["criticality"]
        dep.update({k: v for k, v in body.items() if k != "day"})
        diff = dep["criticality"] - old
        if diff:
            for adj, opened in self.active[name].items():
                advisory = self.advisories[adj]
                severity = advisory["severity"]
                factor = 10 if advisory["exploited_day"] is not None else 1
                self.history.adjust(body["day"], policy.fix_by(opened, severity),
                                    diff * severity * factor)
        self.history.save(body["day"], dep)
        return {"deployment": dep}

    def apply(self, action, name, body, caller, saved_plan=None):
        day = body["day"]
        require(day >= self.day, 409, "stale_time")
        if action == "tokens":
            result = self.rotate(body)
        elif action == "releases":
            result = self.release(body)
        elif action == "yanks":
            result = self.yank(body)
        elif action == "freezes":
            name = body["deployment_id"]
            self.check_path("deployments", name, caller)
            self.freezes[name].append((body["from"], body["until"]))
            result = {"freeze": body}
        elif action == "advisories":
            result = self.publish(body)
        elif action == "exploited":
            result = self.flag(name, day)
        elif action == "scans":
            result = self.scan(name, body)
        elif action == "changes":
            result = self.change(name, body)
        elif action == "plans":
            require(day not in self.planned, 409, "already_planned")
            upgrades = saved_plan
            if upgrades is None:
                upgrades = self.choose(day, body["slots"])
            self.planned.add(day)
            result = {"plan": dict(body, upgrades=upgrades)}
        else:
            raise ValueError("unknown operation")
        self.day = day
        return (201 if action in ("advisories", "releases", "plans", "freezes") else 200), result

    def exposure(self, dep, adj, opened, day, installed, via):
        advisory = self.advisories[adj]
        package = package_id(advisory)
        due = policy.fix_by(opened, advisory["severity"])
        flagged = advisory["exploited_day"]
        return dict(deployment_id=dep, advisory_id=adj, ecosystem=package[0], package=package[1],
                    version=installed[package], opened_day=opened, fix_by=due, via=via[package],
                    exploited=flagged is not None and flagged <= day, overdue=day > due)

    def exposures(self, caller, params):
        if "deployment_id" in params:
            self.check_path("deployments", params["deployment_id"], caller)
            names = [params["deployment_id"]]
        else:
            names = sorted(self.deployments)
        limit, after = pagination(params)
        day = self.history.query_day(params, self.day)
        ecosystem = params.get("ecosystem")
        require(ecosystem is None or ecosystem in ECOSYSTEMS)
        # Filter the advisory catalogue once. Even a filter with no results
        # must not sort or walk the entire fleet's exposure matrix.
        matching = None
        if ecosystem is not None:
            matching = {name for name, item in self.advisories.items()
                        if item["ecosystem"] == ecosystem}
        page = []
        for dep in names:
            if dep < after[0] or caller[0] == "team" and self.deployments[dep]["team_id"] != caller[1]:
                continue
            record, active = self.history.at(dep, day)
            via = None
            for adj in sorted(active if matching is None else active.keys() & matching):
                if (dep, adj) <= after:
                    continue
                if len(page) == limit:
                    return {"exposures": page, "has_more": True}
                if via is None:
                    installed = {(p["ecosystem"], p["package"]): p["version"] for p in record["packages"]}
                    via = origins(installed, self.requirements)
                page.append(self.exposure(dep, adj, active[adj], day, installed, via))
        return {"exposures": page, "has_more": False}
