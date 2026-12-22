"""In-memory projection of the ordered journal."""
import re
from bisect import bisect_right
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
        self.floor = 0
        self.snapshots = defaultdict(list)
        self.transitions = defaultdict(dict)
        self.deltas = defaultdict(lambda: [0, 0, 0, 0])
        self.requires = {}
        self.view = dict(deployments=self.deployments, releases=self.releases,
                         advisories=self.advisories, open=self.open,
                         yanked=self.yanked, freezes=self.freezes,
                         requires=self.requires, spellings=self.spellings)
        if base:
            for role in ("feed", "scanner", "ops"):
                self.tokens[base[role + "_token"]] = (role, None)
            for t in base["teams"]:
                self.tokens[t["token"]] = ("team", t["team_id"])
            self.used.update(self.tokens)
            for d in base["deployments"]:
                self.deployments[d["deployment_id"]] = dict(d, packages={}, last_scan_day=None)
                self.snapshot(d["deployment_id"], 0)

    def snapshot(self, did, day):
        # Packages and windows are replaced wholesale, never mutated in place.
        history = self.snapshots[did]
        if history and history[-1][0] == day:
            history.pop()
        history.append((day, self.deployments[did].copy()))

    def at(self, did, day):
        if day is None or day == self.day:
            return self.deployments[did]
        history = self.snapshots[did]
        return history[bisect_right(history, day, key=lambda row: row[0]) - 1][1]

    def as_of(self, q):
        if "as_of" not in q:
            return self.day
        value = q["as_of"]
        check(re.fullmatch("[0-9]+", value))
        day = int(value)
        check(self.floor <= day <= self.day)
        return day

    def roots(self, packages):
        # An edge exists even if a scan reports an incompatible version.
        graph = {}
        incoming = set()
        for p, v in packages.items():
            text = self.spellings[p][number(p[0], v)]
            targets = {(p[0], req["package"]) for req in self.requires[p, text]}
            graph[p] = targets.intersection(packages)
            incoming.update(graph[p])
        roots = {p: [] for p in packages}
        for root in sorted(packages.keys() - incoming):
            stack, seen = [root], set()
            while stack:
                p = stack.pop()
                if p not in seen:
                    seen.add(p)
                    roots[p].append(root[1])
                    stack.extend(graph[p])
        return roots

    def deployment(self, did, team=None):
        d = self.deployments.get(did)
        check(d and (team is None or d["team_id"] == team), "not_found", 404)
        return d

    def record(self, did, day=None):
        d = self.at(did, day)
        packages = [dict(ecosystem=e, package=p, version=v) for (e, p), v in sorted(d["packages"].items())]
        return {"deployment": dict(d, packages=packages)}

    def account(self, did, aid, day, sign):
        """Add or withdraw the current weight from day onward.

        A not-yet-overdue exposure also has a scheduled increase. Withdrawing
        it cancels that increase, including when a weight changes before due.
        """
        a = self.advisories[aid]
        due = self.open[did, aid]
        flagged = a["exploited_day"] is not None
        weight = sign * self.deployments[did]["criticality"] * a["severity"] * (10 if flagged else 1)
        delta = self.deltas[day]
        delta[0] += sign
        delta[1] += sign * flagged
        delta[3] += weight
        late = self.deltas[max(day, due + 1)]
        late[2] += sign
        late[3] += 4 * weight

    def update(self, did, aid, v, day):
        a = self.advisories[aid]
        k = did, aid
        if matches(a, v):
            if k not in self.open:
                self.open[k] = day + offset(a)
                self.account(did, aid, day, 1)
                self.by_dep[did].add(aid)
                self.transitions[did].setdefault(aid, []).append(day)
        elif k in self.open:
            self.account(did, aid, day, -1)
            del self.open[k]
            self.by_dep[did].remove(aid)
            self.transitions[did][aid].append(day)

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
                requirements = b.get("requires", [])
                self.requires[p, b["version"]] = requirements
                result = 201, {"release": dict(b, ecosystem=p[0], requires=requirements)}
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
            affected = [d for d in self.deployments if (d, target) in self.open]
            for did in affected:
                self.account(did, target, day, -1)
            a["exploited_day"] = day
            for did in affected:
                self.account(did, target, day, 1)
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
            self.snapshot(target, day)
            result = 200, self.record(target)
        elif op == "changes":
            affected = self.by_dep.get(target, ()) if "criticality" in b else ()
            for aid in affected:
                self.account(target, aid, day, -1)
            self.deployments[target].update({k: v for k, v in b.items() if k != "day"})
            for aid in affected:
                self.account(target, aid, day, 1)
            self.snapshot(target, day)
            result = 200, self.record(target)
        elif op == "plans":
            check(day not in self.planned, "already_planned", 409)
            upgrades = policy.choose(self.view, day, b["slots"]) if saved is None else saved
            self.planned.add(day)
            result = 201, {"plan": dict(b, upgrades=upgrades)}
        self.day = day
        return result

    def active(self, did, day, ordered=False):
        # Open and close days alternate. Right bias includes every same-day
        # transition, including close followed by reopening with a new due date.
        if day == self.day:
            ids = self.by_dep.get(did, ())
            for aid in sorted(ids) if ordered else ids:
                yield aid, self.open[did, aid]
        else:
            changes = self.transitions.get(did, {})
            for aid in sorted(changes) if ordered else changes:
                dates = changes[aid]
                n = bisect_right(dates, day)
                if n % 2:
                    yield aid, dates[n - 1] + offset(self.advisories[aid])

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
        day = self.as_of(q)
        rows = []
        for i in [did] if did else sorted(self.deployments):
            d = self.at(i, day)
            via = None
            if i < after[0] or (team and d["team_id"] != team):
                continue
            for aid, due in self.active(i, day, ordered=True):
                if (i, aid) <= after:
                    continue
                a = self.advisories[aid]
                if eco and a["ecosystem"] != eco:
                    continue
                if len(rows) == int(lim):
                    return dict(exposures=rows, has_more=True)
                if via is None:
                    via = self.roots(d["packages"])
                flag = a["exploited_day"]
                p = package_key(a)
                rows.append(dict(deployment_id=i, advisory_id=aid, ecosystem=p[0], package=p[1],
                                 version=d["packages"][p], opened_day=due-offset(a),
                                 fix_by=due, via=via[p], exploited=flag is not None and flag <= day,
                                 overdue=day > due))
        return dict(exposures=rows, has_more=False)

    def summary(self, day=None):
        day = self.day if day is None else day
        total = overdue = exploited = risk = 0
        for date, (count, flags, late, weight) in self.deltas.items():
            if date <= day:
                total += count
                exploited += flags
                overdue += late
                risk += weight
        return dict(day=day, open_exposures=total, overdue=overdue, exploited_open=exploited, risk=risk)
