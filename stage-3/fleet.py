"""Current view of the accepted event history. Records returned to callers are immutable."""
from bisect import bisect_right
from operator import itemgetter

from catalog import Package
from timeline import Timeline, View
from versions import ECOSYSTEMS, key
from contract import Failure, ID, require, route, mutation
from planner import upgrades, restore_plan


def conflict(if_true, code):
    if if_true:
        raise Failure(409, code)


def found(ok):
    if not ok:
        raise Failure(404, "not_found")


def allowance(severity):
    if severity >= 90:
        return 7
    if severity >= 70:
        return 30
    return 90 if severity >= 40 else 180


class Fleet:
    def __init__(self, initial=None):
        self.day = 0
        self.tokens = {}
        self.callers = {}
        self.used = set()
        self.deployments = {}
        self.advisories = {}
        self.catalog = {}
        self.dependencies = False
        self.freezes = {}
        self.running = {}
        self.open = {}  # deployment -> advisory -> (opened, deadline)
        self.planned = set()
        self.replies = {}
        self.timeline = Timeline()
        self.floor = 0
        if initial is not None:
            for role in ("feed", "scanner", "ops"):
                self.rotate(role, initial[role + "_token"])
            for team in initial["teams"]:
                self.rotate("team/" + team["team_id"], team["token"])
            for d in sorted(initial["deployments"], key=itemgetter("deployment_id")):
                did = d["deployment_id"]
                self.deployments[did] = dict(d, packages=[], last_scan_day=None)
                self.running[did] = {}
                self.timeline.views[did] = [View(0, self.deployments[did])]
                self.freezes[did] = []
                self.open[did] = {}

    def rotate(self, who, token):
        if who in self.tokens:
            del self.callers[self.tokens[who]]
        self.tokens[who] = token
        self.callers[token] = who
        self.used.add(token)

    def authenticate(self, header):
        scheme, _, token = (header or "").partition(" ")
        if scheme.lower() != "bearer" or token not in self.callers:
            raise Failure(401, "unauthenticated")
        return self.callers[token]

    def visible(self, who, did):
        return did in self.deployments and (
            not who.startswith("team/") or who[5:] == self.deployments[did]["team_id"])

    def windowed(self, did, day):
        if day % 7 not in self.deployments[did]["windows"]:
            return False
        ranges = self.freezes[did]
        i = bisect_right(ranges, day, key=itemgetter(0))
        return i == 0 or ranges[i - 1][1] < day

    def freeze(self, did, start, end):
        # Store inclusive disjoint intervals. The journal retains individual requests.
        ranges = self.freezes[did]
        lo = bisect_right(ranges, start - 2, key=itemgetter(1))
        hi = bisect_right(ranges, end + 1, key=itemgetter(0))
        if lo < hi:
            start = min(start, ranges[lo][0])
            end = max(end, ranges[hi - 1][1])
        ranges[lo:hi] = [(start, end)]

    def resolve(self, method, path, who):
        op, uid = route(method, path, who.partition("/")[0])
        found(self.exists(op, uid, who))
        return op, uid

    def exists(self, op, uid, who):
        if uid is None:
            return True
        if op in ("exploited", "advisory"):
            return uid in self.advisories
        return self.visible(who, uid)

    def submit(self, who, key, path, body, recorded=None):
        op, uid = route("POST", path, who.partition("/")[0])
        exists = self.exists(op, uid, who)
        try:
            mutation(op, body, key)
        except Failure:
            # A missing path ID takes precedence over an invalid body or key.
            found(exists)
            raise
        index = who, key
        prior = self.replies.get(index)
        if prior:
            found(exists)
            conflict(prior[0] != path or prior[1] != body, "idempotency_key_reuse")
            return prior[2], False
        try:
            # Persist the refusal too. A feed can publish this ID before retry.
            found(exists)
            conflict(body["day"] < self.day, "stale_time")
            response = self.apply(op, uid, body, recorded, who)
            self.day = body["day"]
        except Failure as exc:
            response = exc.response()
        self.replies[index] = path, body, response
        return response, True

    def apply(self, op, uid, b, recorded, who):
        day = b["day"]
        if op == "tokens":
            who = b["role"] if "role" in b else "team/" + b["team_id"]
            found(who in self.tokens)
            conflict(b["token"] in self.used, "token_taken")
            self.rotate(who, b["token"])
            return 200, {"token": {k: v for k, v in b.items() if k != "token"}}
        if op == "freezes":
            did = b["deployment_id"]
            found(self.visible(who, did))
            self.freeze(did, b["from"], b["until"])
            return 201, {"freeze": b}
        if op == "yanks":
            name = key(b)
            package = self.catalog.get(name)
            v = package.released(b["version"]) if package else None
            conflict(v is None, "unknown_release")
            conflict(v in package.yanked, "already_yanked")
            package.yanked.add(v)
            return 200, {"yank": dict(b, ecosystem=name[0], version=v)}
        if op == "releases":
            name = key(b)
            package = self.catalog.setdefault(name, Package(name[0]))
            conflict(package.released(b["version"]) is not None, "already_released")
            requires = b.get("requires", [])
            package.publish(b["version"], requires)
            if requires:
                self.dependencies = True
            return 201, {"release": dict(b, ecosystem=name[0], requires=requires)}
        if op == "advisories":
            aid, name = b["advisory_id"], key(b)
            conflict(aid in self.advisories, "already_exists")
            a = dict(b, ecosystem=name[0], published_day=day, exploited_day=None)
            del a["day"]
            self.advisories[aid] = a
            package = self.catalog.setdefault(name, Package(name[0]))
            package.advise(aid, b["ranges"])
            bit = self.timeline.publish(aid, a)
            due = day + allowance(a["severity"])
            for did, versions in self.running.items():
                if name in versions and aid in package.coverage[versions[name]]:
                    self.open[did][aid] = day, due
                    self.timeline.edit(did, day).add(bit, due)
            return 201, {"advisory": a}
        if op == "exploited":
            a = self.advisories[uid]
            conflict(a["exploited_day"] is not None, "already_exploited")
            self.advisories[uid] = dict(a, exploited_day=day)
            self.timeline.flag(uid, day)
            return 200, {"advisory": self.advisories[uid]}
        if op == "plans":
            conflict(day in self.planned, "already_planned")
            if recorded is None:
                recorded = upgrades(self, day, b["slots"])
            else:
                recorded = restore_plan(self, day, b["slots"], recorded)
            plan = dict(b, upgrades=recorded)
            self.planned.add(day)
            return 201, {"plan": plan}
        previous = self.deployments[uid]
        if op == "scans":
            spellings = {key(p): p["version"] for p in b["packages"]}
            versions = {}
            for name, v in spellings.items():
                package = self.catalog.get(name)
                versions[name] = package.released(v) if package else None
                conflict(versions[name] is None, "unknown_release")
            self.scan(uid, versions, day)
            self.timeline.edit(uid, day).inventory = None
            packages = [dict(ecosystem=eco, package=p, version=v)
                        for (eco, p), v in sorted(spellings.items())]
            record = dict(previous, last_scan_day=day, packages=packages)
        else:
            record = dict(previous, **{k: v for k, v in b.items() if k != "day"})
        self.deployments[uid] = record
        self.timeline.edit(uid, day).record = record
        return 200, {"deployment": record}

    def scan(self, did, versions, day):
        view = self.timeline.edit(did, day)
        previous = self.running[did]
        held = self.open[did]
        for name in previous.keys() | versions.keys():
            if previous.get(name) == versions.get(name):
                continue
            coverage = self.catalog[name].coverage
            old = coverage.get(previous.get(name), frozenset())
            new = coverage.get(versions.get(name), frozenset())
            for aid in old - new:
                view.remove(self.timeline.bits[aid], held.pop(aid)[1])
            for aid in new - old:
                due = day + allowance(self.advisories[aid]["severity"])
                held[aid] = day, due
                view.add(self.timeline.bits[aid], due)
        self.running[did] = versions

    def as_of(self, query):
        if "as_of" not in query:
            return self.day
        values = query["as_of"]
        require(len(values) == 1 and values[0].isascii() and values[0].isdecimal())
        day = int(values[0])
        require(self.floor <= day <= self.day)
        return day

    def read(self, op, uid, who, query):
        if op == "deployment":
            return {"deployment": self.timeline.at(uid, self.as_of(query)).record}
        if op == "advisory":
            return {"advisory": self.advisories[uid]}
        if op == "summary":
            return self.timeline.summary(self.as_of(query))
        return self.page(who, query)

    def page(self, who, query):
        require(all(len(v) == 1 for v in query.values()))
        eco = query.get("ecosystem", [None])[0]
        require(eco is None or eco in ECOSYSTEMS)
        only = query.get("deployment_id", [None])[0]
        if only is not None:
            found(self.visible(who, only))
        limit = query.get("limit", ["100"])[0]
        require(limit.isascii() and limit.isdecimal() and 1 <= int(limit) <= 500)
        limit = int(limit)
        after = ("", "")
        if "after" in query:
            after = tuple(query["after"][0].split("/"))
            require(len(after) == 2 and all(ID.fullmatch(x) for x in after))
        day = self.as_of(query)
        history = self.timeline
        mask = history.ecosystems.get(eco, 0) if eco else -1
        rows = []
        for did in ([only] if only else self.deployments):
            if did < after[0] or not self.visible(who, did):
                continue
            view = history.at(did, day)
            matches = view.held & mask
            if not matches:
                continue
            versions, via = view.inventory_at(self.catalog)
            for aid in history.ordered:
                bit = history.bits[aid]
                if not bit & matches or (did, aid) <= after:
                    continue
                if len(rows) == limit:
                    return {"exposures": rows, "has_more": True}
                a = self.advisories[aid]
                due = next(d for d, bits in view.due.items() if bits & bit)
                name = key(a)
                flagged = a["exploited_day"]
                rows.append(dict(deployment_id=did, advisory_id=aid,
                                 ecosystem=name[0], package=name[1], via=via[name],
                                 version=versions[name], opened_day=due - allowance(a["severity"]),
                                 fix_by=due, exploited=flagged is not None and flagged <= day,
                                 overdue=day > due))
        return {"exposures": rows, "has_more": False}
