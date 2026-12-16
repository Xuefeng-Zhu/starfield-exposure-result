"""Current projections of the reset and the durable stream of writes."""
from bisect import insort
from collections import defaultdict

from history import History, origins
from policy import plan, validate_plan
from risk import Risk
from schema import Problem, require, ID, encode, bounds, parse, fields, number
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
        self.sequence = 0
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
        self.last_full = None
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

    def reconcile(self, d, package, aid, adv, v, day):
        held = self.open[d]
        old = held.get(aid)
        new = None
        if adv and adv["withdrawn_day"] is None and v is not None and matches(v, adv):
            opened = old[0] if old else day
            new = opened, deadline(opened, adv["severity"])
        if new == old:
            return
        self.history.before(self, d, day)
        if old:
            self.risk.remove(d, package, aid, old)
            del held[aid]
        if new:
            held[aid] = new
            self.transitions.update((new[1] - 4, new[1] + 1))
            self.risk.add(d, package, aid, new)

    def apply_event(self, d, day, seq, action, data, historical=False):
        old = self.inventory[d]
        if action == "revision":
            p = key(data)
            if p in old:
                self.reconcile(d, p, data["advisory_id"], data, old[p], day)
            return
        self.history.before(self, d, day)
        if action == "changes":
            if any(self.deployments[d][k] != v for k, v in data.items()):
                self.plan_cache.clear()
                self.last_full = None
                self.deployments[d].update(data)
            return
        inventory = data
        if old != inventory:
            for p in old.keys() | inventory.keys():
                if old.get(p) == inventory.get(p):
                    continue
                for aid, adv in self.by_package.get(p, {}).items():
                    if historical:
                        adv = self.history.revision(aid, (day, seq))
                    self.reconcile(d, p, aid, adv, inventory.get(p), day)
            self.plan_cache.clear()
            self.last_full = None
            self.via[d] = origins(inventory, self.needs)
            self.inventory[d] = inventory
            self.deployments[d]["packages"] = [
                dict(ecosystem=p[0], package=p[1], version=v) for p, v in sorted(inventory.items())]
        self.deployments[d]["last_scan_day"] = day

    def update_deployment(self, d, action, body):
        day = body["day"]
        if action == "scans":
            data = {key(item): item["version"] for item in body["packages"]}
            if any(version(p[0], v) not in self.releases.get(p, ()) for p, v in data.items()):
                conflict("unknown_release")
        else:
            data = {k: v for k, v in body.items() if k != "day"}
        self.sequence += 1
        event = day, self.sequence, action, data
        insort(self.history.local[d], event)
        if day >= self.day:
            self.apply_event(d, *event)
        elif not self.history.repeat_scan(self, d, day, data):
            self.last_full = None
            self.history.rewind(self, d, day)
            self.apply_event(d, *event, historical=True)
            for later in self.history.following(d, day):
                self.apply_event(d, *later, historical=True)
            self.plan_cache.clear()
        return 200, {"deployment": self.deployments[d]}

    def advisory(self, action, aid, body):
        day = body["day"]
        if action == "advisories":
            aid = body["advisory_id"]
            if aid in self.advisories:
                conflict("already_exists")
            adv = dict(named(body), published_day=day, exploited_day=None,
                       amended_day=None, withdrawn_day=None)
            del adv["day"]
        else:
            adv = self.advisories[aid].copy()
            if adv["withdrawn_day"] is not None:
                conflict("withdrawn")
            if action == "exploited":
                if adv["exploited_day"] is not None:
                    conflict("already_exploited")
                since = body.get("since", day)
                if since < adv["published_day"]:
                    conflict("before_publication")
                adv["exploited_day"] = since
                self.history.flagged[aid] = day
                self.risk.exploited |= self.risk.bit[aid]
            elif action == "withdrawal":
                adv["withdrawn_day"] = day
            else:
                adv.update({k: v for k, v in body.items() if k != "day"}, amended_day=day)
        p = key(adv)
        self.advisories[aid] = self.by_package[p][aid] = adv
        if action != "exploited":
            self.sequence += 1
            self.history.revise((day, self.sequence), adv)
            self.risk.publish(aid, adv["severity"], day)
            for d, inventory in self.inventory.items():
                if p in inventory:
                    self.reconcile(d, p, aid, adv, inventory[p], day)
        return (201 if action == "advisories" else 200), {"advisory": adv}

    def apply(self, action, target, body, actor="ops", generation=4):
        day = body["day"]
        earliest = self.day
        if action == "scans" and generation >= 4:
            earliest = max(self.day - 14, self.history.knowledge_floor)
        if day < earliest:
            conflict("stale_time")
        if action == "acceptances":
            d, aid = body["deployment_id"], body["advisory_id"]
            self.visible(actor, d)
            if aid not in self.open[d]:
                conflict("not_exposed")
            self.history.accept(d, aid, day, body["until"])
            self.transitions.add(body["until"] + 1)
            return 201, {"acceptance": {"deployment_id": d, "advisory_id": aid,
                                        "from": day, "until": body["until"]}}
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
                self.last_full = None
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
        if action in ("advisories", "amendments", "exploited", "withdrawal"):
            return self.advisory(action, target, body)
        if action == "plans":
            if day in self.plans:
                conflict("already_planned")
            upgrades = plan(self, day, body["slots"])
            self.plans.add(day)
            return 201, {"plan": dict(body, upgrades=upgrades)}
        return self.update_deployment(target, action, body)

    def write(self, actor, key, action, target, body, generation=4):
        identity = actor, key
        signature = action, target, body
        if identity in self.replies:
            previous, answer = self.replies[identity]
            if signature != previous:
                conflict("idempotency_key_reuse")
            return answer, False
        try:
            status, obj = self.apply(action, target, body, actor, generation)
            if action in ("releases", "advisories", "exploited", "yanks", "amendments",
                          "withdrawal", "acceptances"):
                self.plan_cache.clear()
            self.day = max(self.day, body["day"])
            self.summary_cache = None
        except Problem as error:
            status, obj = error.status, error.body
        if generation < 4 and "advisory" in obj:
            obj = {"advisory": {k: v for k, v in obj["advisory"].items()
                                if k not in ("amended_day", "withdrawn_day")}}
        if generation < 3 and "release" in obj:
            del obj["release"]["requires"]
        answer = status, encode(legacy_reply(obj) if generation == 1 else obj)
        self.replies[identity] = signature, answer
        return answer, True

    def restore_plan(self, key, body, reply):
        document = parse(reply)
        day = body["day"]
        identity = "ops", key
        require(identity not in self.replies and day >= self.day and day not in self.plans)
        fields(document, "plan")
        saved = document["plan"]
        fields(saved, "day slots upgrades")
        number(saved["day"], day, day)
        number(saved["slots"], body["slots"], body["slots"])
        validate_plan(self, day, body["slots"], saved["upgrades"])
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

    def read_days(self, query):
        day = self.as_of(query)
        known = None
        if "known" in query:
            value = query["known"]
            require("as_of" in query and value.isascii() and value.isdecimal())
            known = int(value)
            require(max(day, self.history.knowledge_floor) <= known <= self.day)
        return day, known

    def deployment(self, d, day):
        past = self.history.at(d, day)
        return past.row if past else self.deployments[d]

    def exposures(self, actor, query):
        require(query.keys() <= {"limit", "after", "deployment_id", "ecosystem", "as_of", "known"})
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
        day, known = self.read_days(query)
        rows = []
        for d in deployments:
            if d < cursor[0] or actor not in ("ops", "team/" + self.deployments[d]["team_id"]):
                continue
            past = self.history.at(d, day, known)
            held = past.opened(self.risk.ids) if past else self.open[d]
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
                until = self.history.until(d, a, day)
                since = adv["exploited_day"]
                flagged = since is not None and since <= day and (
                    known is None or self.history.flagged[a] <= known)
                rows.append(dict(deployment_id=d, advisory_id=a, ecosystem=p[0], package=p[1],
                                 version=inventory[p], via=via[p], opened_day=opened,
                                 fix_by=due, exploited=flagged, accepted_until=until,
                                 overdue=day > due and until is None))
        return dict(exposures=rows, has_more=False)

    def summary(self, day, known=None):
        if day == self.day and self.summary_cache is not None:
            return self.summary_cache
        flags = self.risk.exploited
        if day != self.day:
            flags = sum(self.risk.bit[a] for a, adv in self.advisories.items()
                        if adv["exploited_day"] is not None and adv["exploited_day"] <= day
                        and (known is None or self.history.flagged[a] <= known))
        result = self.risk.summary(day, self.deployments, self.history, flags, known)
        if day == self.day:
            self.summary_cache = result
        return result
