"""Current projections of the reset and the durable stream of writes."""
from collections import defaultdict
import json

from history import History, origins
from policy import plan
from risk import Risk
from schema import Problem, require, ID, encode, bounds
from versions import ECOSYSTEMS, key, named, version


def matches(v, adv):
    eco = adv["ecosystem"]
    return any((r["introduced"] is None or version(eco, r["introduced"]) <= version(eco, v))
               and (r["fixed"] is None or version(eco, v) < version(eco, r["fixed"]))
               for r in adv["ranges"])


def deadline(day, severity):
    return day + (7 if severity >= 90 else 30 if severity >= 70 else
                  90 if severity >= 40 else 180)


def conflict(code):
    raise Problem(409, code)


def legacy_reply(obj):
    """Stage 1 responses predate ecosystem fields, including nested records."""
    if isinstance(obj, dict):
        return {k: legacy_reply(v) for k, v in obj.items() if k != "ecosystem"}
    if isinstance(obj, list):
        return [legacy_reply(item) for item in obj]
    return obj


class Fleet:
    def __init__(self, initial=None):
        self.day = 0
        self.tokens = {}
        self.deployments = {}
        self.inventory = {}
        self.open = {}
        self.history = History()
        self.via = {}
        self.needs = {}
        self.risk = Risk()
        self.by_package = defaultdict(dict)
        self.releases = defaultdict(dict)
        self.yanked = defaultdict(set)
        self.frozen = defaultdict(list)
        self.advisories = {}
        self.plans = set()
        self.plan_cache = {}
        self.transitions = set()
        self.replies = {}
        self.summary_cache = None
        if initial:
            for role in ("feed", "scanner", "ops"):
                self.tokens[role] = initial[role + "_token"]
            for team in initial["teams"]:
                self.tokens["team/" + team["team_id"]] = team["token"]
            for row in initial["deployments"]:
                d = row["deployment_id"]
                self.deployments[d] = dict(row, packages=[], last_scan_day=None)
                self.inventory[d] = {}
                self.open[d] = {}
                self.via[d] = {}
        self.callers = {token: actor for actor, token in self.tokens.items()}
        self.used = set(self.callers)

    def visible(self, actor, deployment):
        row = self.deployments.get(deployment)
        if not row or actor not in ("ops", "scanner", "team/" + row["team_id"]):
            raise Problem(404, "not_found")
        return row

    def scan(self, d, body):
        inventory = {key(item): item["version"] for item in body["packages"]}
        if any(version(p[0], v) not in self.releases.get(p, ()) for p, v in inventory.items()):
            conflict("unknown_release")
        held = self.open[d]
        old = self.inventory[d]
        day = body["day"]
        self.history.before(self, d, day)
        for p in old.keys() | inventory.keys():
            if old.get(p) == inventory.get(p):
                continue
            for aid, adv in self.by_package.get(p, {}).items():
                if p in inventory and matches(inventory[p], adv):
                    if aid not in held:
                        due = deadline(day, adv["severity"])
                        held[aid] = day, due
                        self.transitions.update((due - 4, due + 1))
                        self.risk.add(d, p, aid, due)
                elif aid in held:
                    self.risk.remove(d, p, aid, held.pop(aid)[1])
        if old != inventory:
            self.plan_cache.clear()
            self.via[d] = origins(inventory, self.needs)
        self.inventory[d] = inventory
        self.deployments[d].update(last_scan_day=day, packages=sorted(
            map(named, body["packages"]), key=key))

    def apply(self, action, target, body, actor="ops"):
        day = body["day"]
        if day < self.day:
            conflict("stale_time")
        if action == "tokens":
            actor = body["role"] if "role" in body else "team/" + body["team_id"]
            if actor not in self.tokens:
                raise Problem(404, "not_found")
            token = body["token"]
            if token in self.used:
                conflict("token_taken")
            del self.callers[self.tokens[actor]]
            self.tokens[actor] = token
            self.used.add(token)
            self.callers[token] = actor
            return 200, {"token": {k: v for k, v in body.items() if k != "token"}}
        if action == "freezes":
            d = body["deployment_id"]
            self.visible(actor, d)
            self.frozen[d].append((body["from"], body["until"]))
            return 201, {"freeze": body}
        if action in ("releases", "yanks"):
            package = key(body)
            order = version(package[0], body["version"])
            if action == "yanks":
                if order not in self.releases.get(package, ()):
                    conflict("unknown_release")
                if order in self.yanked[package]:
                    conflict("already_yanked")
                self.yanked[package].add(order)
                return 200, {"yank": dict(named(body), version=self.releases[package][order])}
            if order in self.releases[package]:
                conflict("already_released")
            self.releases[package][order] = body["version"]
            requires = body.get("requires", [])
            if requires:
                eco = package[0]
                self.needs[package, order] = {
                    (eco, req["package"]): bounds(eco, req["range"]) for req in requires}
            return 201, {"release": dict(named(body), requires=requires)}
        if action == "advisories":
            aid, package = body["advisory_id"], key(body)
            if aid in self.advisories:
                conflict("already_exists")
            adv = dict(named(body), published_day=day, exploited_day=None)
            del adv["day"]
            self.advisories[aid] = self.by_package[package][aid] = adv
            self.risk.publish(aid, adv["severity"])
            due = deadline(day, adv["severity"])
            self.transitions.update((due - 4, due + 1))
            for d, inventory in self.inventory.items():
                if package in inventory and matches(inventory[package], adv):
                    self.history.before(self, d, day)
                    self.open[d][aid] = day, due
                    self.risk.add(d, package, aid, due)
            return 201, {"advisory": adv}
        if action == "exploited":
            adv = self.advisories[target]
            if adv["exploited_day"] is not None:
                conflict("already_exploited")
            adv["exploited_day"] = day
            self.risk.exploited |= self.risk.bit[target]
            return 200, {"advisory": adv}
        if action == "plans":
            if day in self.plans:
                conflict("already_planned")
            upgrades = plan(self, day, body["slots"])
            self.plans.add(day)
            return 201, {"plan": dict(body, upgrades=upgrades)}
        if action == "scans":
            self.scan(target, body)
        else:
            self.history.before(self, target, day)
            settings = {k: v for k, v in body.items() if k != "day"}
            if any(self.deployments[target][k] != v for k, v in settings.items()):
                self.plan_cache.clear()
                self.deployments[target].update(settings)
        return 200, {"deployment": self.deployments[target]}

    def write(self, actor, key, action, target, body, generation=3):
        identity = actor, key
        signature = action, target, body
        if identity in self.replies:
            previous, answer = self.replies[identity]
            if signature != previous:
                conflict("idempotency_key_reuse")
            return answer, False
        try:
            status, obj = self.apply(action, target, body, actor)
            if action in ("releases", "advisories", "exploited", "yanks"):
                self.plan_cache.clear()
            self.day = body["day"]
            self.summary_cache = None
        except Problem as error:
            status, obj = error.status, error.body
        if generation < 3 and "release" in obj:
            del obj["release"]["requires"]
        answer = status, encode(legacy_reply(obj) if generation == 1 else obj)
        self.replies[identity] = signature, answer
        return answer, True

    def restore_plan(self, key, body, reply):
        document = json.loads(reply)
        day = body["day"]
        identity = "ops", key
        require(identity not in self.replies and day >= self.day and day not in self.plans)
        require(type(document) is dict and document.keys() == {"plan"})
        saved = document["plan"]
        require(type(saved) is dict and saved.keys() == {"day", "slots", "upgrades"})
        require(saved["day"] == day and saved["slots"] == body["slots"])
        require(isinstance(saved["upgrades"], list))
        self.plans.add(day)
        self.day = day
        self.summary_cache = None
        self.replies[identity] = (("plans", None, body), (201, reply))

    def as_of(self, query):
        if "as_of" not in query:
            return self.day
        value = query["as_of"]
        require(value.isascii() and value.isdecimal())
        day = int(value)
        require(self.history.floor <= day <= self.day)
        return day

    def deployment(self, d, day):
        past = self.history.at(d, day)
        return past.row if past else self.deployments[d]

    def exposures(self, actor, query):
        require(query.keys() <= {"limit", "after", "deployment_id", "ecosystem", "as_of"})
        eco = query.get("ecosystem")
        require(eco is None or eco in ECOSYSTEMS)
        if "deployment_id" in query:
            d = query["deployment_id"]
            self.visible(actor, d)
            deployments = [d]
        else:
            deployments = sorted(self.deployments)
        limit = query.get("limit", "100")
        require(limit.isascii() and limit.isdecimal() and len(limit.lstrip("0")) <= 3)
        limit = int(limit.lstrip("0") or "0")
        require(1 <= limit <= 500)
        cursor = ("", "")
        if "after" in query:
            cursor = tuple(query["after"].split("/"))
            require(len(cursor) == 2 and all(ID.fullmatch(x) for x in cursor))
        day = self.as_of(query)
        rows = []
        for d in deployments:
            if d < cursor[0] or actor not in ("ops", "team/" + self.deployments[d]["team_id"]):
                continue
            past = self.history.at(d, day)
            held = past.opened if past else self.open[d]
            inventory = past.inventory if past else self.inventory[d]
            via = past.via if past else self.via[d]
            for a in sorted(held):
                if (d, a) <= cursor:
                    continue
                adv = self.advisories[a]
                if eco is not None and eco != adv["ecosystem"]:
                    continue
                if len(rows) == limit:
                    return dict(exposures=rows, has_more=True)
                opened, due = held[a]
                p = key(adv)
                rows.append(dict(deployment_id=d, advisory_id=a, ecosystem=p[0], package=p[1],
                                 version=inventory[p], via=via[p], opened_day=opened,
                                 fix_by=due, exploited=adv["exploited_day"] is not None and adv["exploited_day"] <= day,
                                 overdue=day > due))
        return dict(exposures=rows, has_more=False)

    def summary(self, day):
        if day == self.day and self.summary_cache is not None:
            return self.summary_cache
        flags = self.risk.exploited
        if day != self.day:
            flags = sum(self.risk.bit[a] for a, adv in self.advisories.items()
                        if adv["exploited_day"] is not None and adv["exploited_day"] <= day)
        result = self.risk.summary(day, self.deployments, self.history, flags)
        if day == self.day:
            self.summary_cache = result
        return result
