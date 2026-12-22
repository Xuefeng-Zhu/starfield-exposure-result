"""In-memory projection of the ordered journal."""
import re
from collections import defaultdict
import policy
from rules import check, name
from versions import ECOSYSTEMS, number


def package_key(row):
    return row.get("ecosystem", "plain"), row["package"]


def offset(a):
    s = a["severity"]
    return 7 if s >= 90 else 30 if s >= 70 else 90 if s >= 40 else 180


def matches(a, v):
    if v is None:
        return False
    eco = a["ecosystem"]
    n = number(eco, v)
    return any((r["introduced"] is None or number(eco, r["introduced"]) <= n)
               and (r["fixed"] is None or n < number(eco, r["fixed"])) for r in a["ranges"])


class Fleet:
    def __init__(self, base=None):
        self.day = 0
        self.tokens = {}
        self.used = set()
        self.keys = {}
        self.planned = set()
        self.releases = {}
        self.spellings = defaultdict(dict)
        self.yanked = set()
        self.freezes = defaultdict(list)
        self.advisories = {}
        self.by_package = defaultdict(list)
        self.deployments = {}
        self.open = {}
        self.by_dep = defaultdict(set)
        self.summary_cache = None
        self.view = dict(deployments=self.deployments, releases=self.releases,
                         advisories=self.advisories, open=self.open,
                         yanked=self.yanked, freezes=self.freezes)
        if base:
            for role in ("feed", "scanner", "ops"):
                self.tokens[base[role + "_token"]] = (role, None)
            for t in base["teams"]:
                self.tokens[t["token"]] = ("team", t["team_id"])
            self.used.update(self.tokens)
            for d in base["deployments"]:
                self.deployments[d["deployment_id"]] = dict(d, packages={}, last_scan_day=None)

    def deployment(self, did, team=None):
        d = self.deployments.get(did)
        check(d and (team is None or d["team_id"] == team), "not_found", 404)
        return d

    def record(self, did):
        d = self.deployments[did]
        packages = [dict(ecosystem=e, package=p, version=v) for (e, p), v in sorted(d["packages"].items())]
        return {"deployment": dict(d, packages=packages)}

    def update(self, did, aid, v, day):
        a = self.advisories[aid]
        k = did, aid
        if matches(a, v):
            if k not in self.open:
                self.open[k] = day + offset(a)
                self.by_dep[did].add(aid)
        elif k in self.open:
            del self.open[k]
            self.by_dep[did].remove(aid)

    def apply(self, op, target, b, saved=None):
        day = b["day"]
        check(day >= self.day, "stale_time", 409)
        if op == "tokens":
            identity = (b.get("role", "team"), b.get("team_id"))
            old = next((k for k, v in self.tokens.items() if v == identity), None)
            check(old is not None, "not_found", 404)
            check(b["token"] not in self.used, "token_taken", 409)
            del self.tokens[old]
            self.tokens[b["token"]] = identity
            self.used.add(b["token"])
            result = 200, {"token": {k: v for k, v in b.items() if k != "token"}}
        elif op in ("releases", "yanks"):
            p = package_key(b)
            order = number(p[0], b["version"])
            prior = self.spellings.get(p, {}).get(order)
            if op == "releases":
                check(prior is None, "already_released", 409)
                self.releases.setdefault(p, {})[b["version"]] = day
                self.spellings[p][order] = b["version"]
                result = 201, {"release": dict(b, ecosystem=p[0])}
            else:
                check(prior is not None, "unknown_release", 409)
                check((p, prior) not in self.yanked, "already_yanked", 409)
                self.yanked.add((p, prior))
                result = 200, {"yank": dict(b, ecosystem=p[0], version=prior)}
        elif op == "freezes":
            did = b["deployment_id"]
            self.deployment(did, target)
            self.freezes[did].append((b["from"], b["until"]))
            result = 201, {"freeze": b}
        elif op == "advisories":
            aid, p = b["advisory_id"], package_key(b)
            check(aid not in self.advisories, "already_exists", 409)
            a = dict(b, ecosystem=p[0], published_day=day, exploited_day=None)
            del a["day"]
            self.advisories[aid] = a
            self.by_package[p].append(aid)
            for did, d in self.deployments.items():
                self.update(did, aid, d["packages"].get(p), day)
            result = 201, {"advisory": a}
        elif op == "exploited":
            a = self.advisories[target]
            check(a["exploited_day"] is None, "already_exploited", 409)
            a["exploited_day"] = day
            result = 200, {"advisory": a}
        elif op == "scans":
            d = self.deployments[target]
            pkgs = {package_key(p): p["version"] for p in b["packages"]}
            for p, v in pkgs.items():
                check(number(p[0], v) in self.spellings.get(p, {}), "unknown_release", 409)
            old = d["packages"]
            for p in old.keys() | pkgs.keys():
                if old.get(p) != pkgs.get(p):
                    for aid in self.by_package.get(p, ()):
                        self.update(target, aid, pkgs.get(p), day)
            d.update(packages=pkgs, last_scan_day=day)
            result = 200, self.record(target)
        elif op == "changes":
            self.deployments[target].update({k: v for k, v in b.items() if k != "day"})
            result = 200, self.record(target)
        elif op == "plans":
            check(day not in self.planned, "already_planned", 409)
            upgrades = policy.choose(self.view, day, b["slots"]) if saved is None else saved
            self.planned.add(day)
            result = 201, {"plan": dict(b, upgrades=upgrades)}
        self.day = day
        self.summary_cache = None
        return result

    def exposures(self, q, team):
        did = q.get("deployment_id")
        if did is not None:
            self.deployment(did, team)
        eco = q.get("ecosystem")
        check(eco is None or eco in ECOSYSTEMS)
        lim = q.get("limit", "100")
        check(re.fullmatch("[0-9]+", lim) and 1 <= int(lim) <= 500)
        after = ("", "")
        if "after" in q:
            after = tuple(q["after"].split("/"))
            check(len(after) == 2)
            for ident in after:
                name(ident)
        rows = []
        for i in [did] if did else sorted(self.deployments):
            d = self.deployments[i]
            if i < after[0] or (team and d["team_id"] != team):
                continue
            for aid in sorted(self.by_dep.get(i, ())):
                if (i, aid) <= after:
                    continue
                a = self.advisories[aid]
                if eco and a["ecosystem"] != eco:
                    continue
                if len(rows) == int(lim):
                    return dict(exposures=rows, has_more=True)
                due = self.open[i, aid]
                p = package_key(a)
                rows.append(dict(deployment_id=i, advisory_id=aid, ecosystem=p[0], package=p[1],
                                 version=d["packages"][p], opened_day=due-offset(a),
                                 fix_by=due, exploited=a["exploited_day"] is not None,
                                 overdue=self.day > due))
        return dict(exposures=rows, has_more=False)

    def summary(self):
        if self.summary_cache is None:
            overdue = exploited = risk = 0
            for (did, aid), due in self.open.items():
                a = self.advisories[aid]
                flag = a["exploited_day"] is not None
                late = self.day > due
                overdue += late
                exploited += flag
                risk += (self.deployments[did]["criticality"] * a["severity"]
                         * (10 if flag else 1) * (5 if late else 1))
            self.summary_cache = dict(day=self.day, open_exposures=len(self.open),
                                      overdue=overdue, exploited_open=exploited, risk=risk)
        return self.summary_cache
