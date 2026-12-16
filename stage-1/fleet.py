"""Current projections of the reset and the durable stream of writes."""
from collections import defaultdict

from policy import plan
from schema import Problem, version, require, ID, encode


def matches(v, adv):
    return any((r["introduced"] is None or version(r["introduced"]) <= version(v))
               and (r["fixed"] is None or version(v) < version(r["fixed"]))
               for r in adv["ranges"])


def deadline(day, severity):
    return day + (7 if severity >= 90 else 30 if severity >= 70 else
                  90 if severity >= 40 else 180)


def conflict(code):
    raise Problem(409, code)


class Fleet:
    def __init__(self, initial=None):
        self.day = 0
        self.tokens = {}
        self.deployments = {}
        self.inventory = {}
        self.open = {}
        self.by_package = defaultdict(dict)
        self.releases = defaultdict(set)
        self.advisories = {}
        self.plans = set()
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
        self.callers = {token: actor for actor, token in self.tokens.items()}
        self.used = set(self.callers)

    def visible(self, actor, deployment):
        row = self.deployments.get(deployment)
        if not row or actor not in ("ops", "scanner", "team/" + row["team_id"]):
            raise Problem(404, "not_found")
        return row

    def scan(self, d, body):
        inventory = {item["package"]: item["version"] for item in body["packages"]}
        if any(v not in self.releases.get(p, ()) for p, v in inventory.items()):
            conflict("unknown_release")
        held = self.open[d]
        old = self.inventory[d]
        day = body["day"]
        for p in old.keys() | inventory.keys():
            if old.get(p) == inventory.get(p):
                continue
            for aid, adv in self.by_package.get(p, {}).items():
                if p in inventory and matches(inventory[p], adv):
                    if aid not in held:
                        held[aid] = day, deadline(day, adv["severity"])
                else:
                    held.pop(aid, None)
        self.inventory[d] = inventory
        self.deployments[d].update(last_scan_day=day, packages=sorted(
            body["packages"], key=lambda item: item["package"]))

    def apply(self, action, target, body):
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
        if action == "releases":
            releases = self.releases[body["package"]]
            if body["version"] in releases:
                conflict("already_released")
            releases.add(body["version"])
            return 201, {"release": body}
        if action == "advisories":
            aid, package = body["advisory_id"], body["package"]
            if aid in self.advisories:
                conflict("already_exists")
            adv = dict(body, published_day=day, exploited_day=None)
            del adv["day"]
            self.advisories[aid] = self.by_package[package][aid] = adv
            due = deadline(day, adv["severity"])
            for d, inventory in self.inventory.items():
                if package in inventory and matches(inventory[package], adv):
                    self.open[d][aid] = day, due
            return 201, {"advisory": adv}
        if action == "exploited":
            adv = self.advisories[target]
            if adv["exploited_day"] is not None:
                conflict("already_exploited")
            adv["exploited_day"] = day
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
            self.deployments[target].update({k: v for k, v in body.items() if k != "day"})
        return 200, {"deployment": self.deployments[target]}

    def write(self, actor, key, action, target, body):
        identity = actor, key
        signature = action, target, body
        if identity in self.replies:
            previous, answer = self.replies[identity]
            if signature != previous:
                conflict("idempotency_key_reuse")
            return answer, False
        try:
            status, obj = self.apply(action, target, body)
            self.day = body["day"]
            self.summary_cache = None
        except Problem as error:
            status, obj = error.status, error.body
        answer = status, encode(obj)
        self.replies[identity] = signature, answer
        return answer, True

    def exposures(self, actor, query):
        require(query.keys() <= {"limit", "after", "deployment_id"})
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
        rows = []
        for d in deployments:
            if d < cursor[0] or actor not in ("ops", "team/" + self.deployments[d]["team_id"]):
                continue
            for a in sorted(self.open[d]):
                if (d, a) <= cursor:
                    continue
                if len(rows) == limit:
                    return dict(exposures=rows, has_more=True)
                opened, due = self.open[d][a]
                adv = self.advisories[a]
                p = adv["package"]
                rows.append(dict(deployment_id=d, advisory_id=a, package=p,
                                 version=self.inventory[d][p], opened_day=opened,
                                 fix_by=due, exploited=adv["exploited_day"] is not None,
                                 overdue=self.day > due))
        return dict(exposures=rows, has_more=False)

    def summary(self):
        if self.summary_cache is None:
            total = late = flagged = risk = 0
            for d, held in self.open.items():
                criticality = self.deployments[d]["criticality"]
                total += len(held)
                for a, (_, due) in held.items():
                    adv = self.advisories[a]
                    exploited = adv["exploited_day"] is not None
                    flagged += exploited
                    late += self.day > due
                    risk += criticality * adv["severity"] * (10 if exploited else 1) * (
                        5 if self.day > due else 1)
            self.summary_cache = dict(day=self.day, open_exposures=total, overdue=late,
                                      exploited_open=flagged, risk=risk)
        return self.summary_cache
