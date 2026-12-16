"""Materialised fleet state. Only successful commands mutate this projection."""

from bisect import bisect_right, insort
from collections import OrderedDict, defaultdict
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
        self.feed_changes = defaultdict(list)
        self.affected = OrderedDict()
        self.installed = {d: {} for d in self.deployments}
        self.serial = 0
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
        if not slots:
            return []
        frozen = {name for name, periods in self.freezes.items()
                  if any(start <= day <= end for start, end in periods)}
        deployments = {name: d for name, d in self.deployments.items() if name not in frozen}
        advisories = {k: v for k, v in self.advisories.items() if v["withdrawn_day"] is None}
        opened = {}
        groups = {}
        for name in deployments:
            active = self.history.current(name)
            signature = tuple(active.groups.items())
            if signature not in groups:
                groups[signature] = list(active.pairs(self.history.ids, active.bits))
            for adj, start in groups[signature]:
                opened[name, adj] = start
        for name, accepted in self.history.acceptances.items():
            for adj in accepted:
                if self.history.accepted(name, adj, day) is not None:
                    opened.pop((name, adj), None)
        return policy.choose(day, slots, deployments, advisories, self.releases, opened,
                             self.requirements)

    def matches(self, package, version, moment, replay):
        if version is None:
            return 0
        # The affected set is stable between revisions of this package.
        # Cache by semantic version, including aliases and late observations.
        changes = self.feed_changes[package]
        revision = bisect_right(changes, moment) if replay else len(changes)
        key = package, version_key(package[0], version), revision
        if key in self.affected:
            self.affected.move_to_end(key)
            return self.affected[key]
        result = 0
        for adj in self.by_package[package]:
            advisory = self.history.revision(adj, moment) if replay else self.advisories[adj]
            if advisory and advisory["withdrawn_day"] is None and contains(advisory, version):
                result |= self.history.bits[adj]
        self.affected[key] = result
        if len(self.affected) > 32768:
            self.affected.popitem(last=False)
        return result

    def coverage(self, name, advisory, day):
        package = package_id(advisory)
        version = self.installed[name].get(package)
        if version is None:
            return
        adj = advisory["advisory_id"]
        exposed = advisory["withdrawn_day"] is None and contains(advisory, version)
        bit = self.history.bits[adj]
        if exposed != bool(self.history.current(name).bits & bit):
            active = self.history.change_openings(name, day)
            active.transition(day, 0 if exposed else bit, bit if exposed else 0)

    def update_feed(self, action, name, body, moment):
        day = body["day"]
        if action == "advisories":
            name = body["advisory_id"]
            require(name not in self.advisories, 409, "already_exists")
            advisory = dict(explicit(body), exploited_day=None, amended_day=None, withdrawn_day=None)
            advisory["published_day"] = advisory.pop("day")
            self.by_package[package_id(body)].append(name)
        else:
            advisory = self.advisories[name].copy()
            require(advisory["withdrawn_day"] is None, 409, "withdrawn")
            if action == "exploited":
                since = body.get("since", day)
                require(since >= advisory["published_day"], 409, "before_publication")
                require(advisory["exploited_day"] is None, 409, "already_exploited")
                advisory["exploited_day"] = since
                self.history.flags[name] = since, day
                self.advisories[name] = advisory
                return {"advisory": advisory}
            if action == "withdrawal":
                advisory["withdrawn_day"] = day
            else:
                advisory.update({key: value for key, value in body.items() if key != "day"})
                advisory["amended_day"] = day
        self.advisories[name] = advisory
        self.history.add_revision(moment, advisory)
        self.feed_changes[package_id(advisory)].append(moment)
        for dep in self.deployments:
            self.coverage(dep, advisory, day)
        return {"advisory": advisory}

    def scan(self, name, body, moment):
        now = {package_id(item): item["version"] for item in body["packages"]}
        require(all((pkg, version_key(pkg[0], v)) in self.released for pkg, v in now.items()),
                409, "unknown_release")
        self.history.record_edit(name, moment, "scans", now)
        late = body["day"] < self.day
        if late:
            later = self.history.rewind(name, moment, self.day)
            record, _ = self.history.at(name, body["day"])
            self.deployments[name] = record.copy()
            self.installed[name] = {package_id(p): p["version"] for p in record["packages"]}
        self.install(name, now, moment, late)
        if late:
            for at, action, data in later:
                if action == "coverage":
                    self.coverage(name, data, at[0])
                elif action == "scans":
                    self.install(name, data, at, True)
                else:
                    self.change(name, data)
        return {"deployment": self.deployments[name]}

    def install(self, name, now, moment, replay):
        day = moment[0]
        previous = self.installed[name]
        for package in previous.keys() | now.keys():
            if previous.get(package) == now.get(package) or package not in self.by_package:
                continue
            before = self.matches(package, previous.get(package), moment, replay)
            after = self.matches(package, now.get(package), moment, replay)
            if before != after:
                active = self.history.change_openings(name, day)
                active.transition(day, before & ~after, after & ~before)
        self.installed[name] = now
        dep = self.deployments[name]
        dep["packages"] = [scanned_package(*pkg, now[pkg]) for pkg in sorted(now)]
        dep["last_scan_day"] = day
        self.history.save(day, dep)

    def change(self, name, body):
        dep = self.deployments[name]
        dep.update({k: v for k, v in body.items() if k != "day"})
        self.history.save(body["day"], dep)
        return {"deployment": dep}

    def acceptance(self, caller, body):
        name = body["deployment_id"]
        adj = body["advisory_id"]
        self.check_path("deployments", name, caller)
        require(self.history.current(name).bits & self.history.bits.get(adj, 0), 409, "not_exposed")
        self.history.accept(name, adj, body["day"], body["until"])
        result = body.copy()
        result["from"] = result.pop("day")
        return {"acceptance": result}

    def apply(self, action, name, body, caller, saved_plan=None):
        day = body["day"]
        minimum = self.day
        if action == "scans":
            minimum = max(self.history.knowledge_floor, self.day - 14)
        require(day >= minimum, 409, "stale_time")
        self.serial += 1
        moment = day, self.serial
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
        elif action in ("advisories", "amendments", "withdrawal", "exploited"):
            result = self.update_feed(action, name, body, moment)
        elif action == "scans":
            result = self.scan(name, body, moment)
        elif action == "changes":
            self.history.record_edit(name, moment, action, body)
            result = self.change(name, body)
        elif action == "acceptances":
            result = self.acceptance(caller, body)
        elif action == "plans":
            require(day not in self.planned, 409, "already_planned")
            upgrades = saved_plan
            if upgrades is None:
                upgrades = self.choose(day, body["slots"])
            self.planned.add(day)
            result = {"plan": dict(body, upgrades=upgrades)}
        else:
            raise ValueError("unknown operation")
        self.day = max(day, self.day)
        return (201 if action in ("advisories", "releases", "plans", "freezes", "acceptances") else 200), result

    def exposure(self, dep, adj, opened, day, known, installed, via):
        advisory = self.history.revision(adj, (day, self.serial))
        package = package_id(advisory)
        due = policy.fix_by(opened, advisory["severity"])
        until = self.history.accepted(dep, adj, day)
        return dict(deployment_id=dep, advisory_id=adj, ecosystem=package[0], package=package[1],
                    version=installed[package], opened_day=opened, fix_by=due, via=via[package],
                    exploited=self.history.exploited(adj, day, known), accepted_until=until,
                    overdue=until is None and day > due)

    def exposures(self, caller, params):
        if "deployment_id" in params:
            self.check_path("deployments", params["deployment_id"], caller)
            names = [params["deployment_id"]]
        else:
            names = sorted(self.deployments)
        limit, after = pagination(params)
        day, known = self.history.view(params, self.day)
        ecosystem = params.get("ecosystem")
        require(ecosystem is None or ecosystem in ECOSYSTEMS)
        # Filter the advisory catalogue once. Even a filter with no results
        # must not sort or walk the entire fleet's exposure matrix.
        matching = -1
        if ecosystem is not None:
            matching = sum(self.history.bits[name] for name, item in self.advisories.items()
                           if item["ecosystem"] == ecosystem)
        page = []
        for dep in names:
            if dep < after[0] or caller[0] == "team" and self.deployments[dep]["team_id"] != caller[1]:
                continue
            record, active = self.history.at(dep, day, known)
            via = None
            for adj, opened in sorted(active.pairs(self.history.ids, matching)):
                if (dep, adj) <= after:
                    continue
                if len(page) == limit:
                    return {"exposures": page, "has_more": True}
                if via is None:
                    installed = {(p["ecosystem"], p["package"]): p["version"] for p in record["packages"]}
                    via = origins(installed, self.requirements)
                page.append(self.exposure(dep, adj, opened, day, known, installed, via))
        return {"exposures": page, "has_more": False}
