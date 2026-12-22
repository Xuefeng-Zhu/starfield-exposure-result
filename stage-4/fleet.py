"""In-memory projection of the ordered journal."""
import re
from heapq import merge
from types import MappingProxyType
from bisect import bisect_right
from collections import defaultdict, deque
import policy
from rules import check, name
from versions import ECOSYSTEMS, number


def package_key(row):
    return row.get("ecosystem", "plain"), row["package"]


def offset(a):
    s = a["severity"]
    return 7 if s >= 90 else 30 if s >= 70 else 90 if s >= 40 else 180


def matches(a, v):
    if v is None or a["withdrawn_day"] is not None:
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
        self.floor = self.known_floor = 0
        self.sequence = 0
        self.scan_log = defaultdict(list)
        self.revisions = defaultdict(list)
        self.flag_day = {}
        self.acceptances = defaultdict(list)
        self.prior = defaultdict(list)
        self.corrections = defaultdict(lambda: defaultdict(lambda: [0, 0, 0, 0]))
        self.plans = deque()
        self.scans = deque()
        self.snapshots = defaultdict(list)
        self.transitions = defaultdict(dict)
        self.deltas = defaultdict(lambda: [0, 0, 0, 0])
        self.requires = {}
        self.state = dict(deployments=self.deployments, releases=self.releases,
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

    def settings_at(self, did, day):
        history = self.snapshots[did]
        return history[bisect_right(history, day, key=lambda row: row[0]) - 1][1]

    def at(self, did, day, known=None):
        if day is None or day == self.day:
            return self.deployments[did]
        settings = self.settings_at(did, day)
        history = self.scan_log[did]
        i = bisect_right(history, day, key=lambda row: row[0])
        while i:
            event, _, arrived, packages = history[i - 1]
            if known is None or arrived <= known:
                return dict(settings, last_scan_day=event, packages=packages)
            i -= 1
        return dict(settings, last_scan_day=None, packages={})

    def cutoffs(self, q):
        day = self.as_of(q)
        if "known" not in q:
            return day, self.day
        check("as_of" in q and re.fullmatch("[0-9]+", q["known"]))
        known = int(q["known"])
        check(max(day, self.known_floor) <= known <= self.day)
        return day, known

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
        until = self.accepted((did, aid), day)
        start = day if until is None else until + 1
        self.deltas[start][3] += weight
        late = self.deltas[max(start, due + 1)]
        late[2] += sign
        late[3] += 4 * weight

    def accepted(self, pair, day):
        history = self.acceptances.get(pair)
        if history:
            n = bisect_right(history, day, key=lambda row: row[0])
            if n and day <= history[n - 1][1]:
                return history[n - 1][1]
        return None

    def evidence(self, day):
        # Arrival is the highest request day seen upon acceptance. Sequence
        # orders scans and plans even when they arrive at the same high water.
        for log in (self.plans, self.scans):
            while log and log[0][1] < day - 28:
                log.popleft()
        active = {pair: h[-1][1] for pair, h in self.acceptances.items() if h[-1][1] >= day}
        return dict(self.state, plans=tuple(self.plans), scans=tuple(self.scans),
                    accepted_until=MappingProxyType(active))

    @property
    def view(self):
        return self.evidence(self.day)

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

    def revise(self, aid, op, b):
        old = self.advisories[aid]
        day = b["day"]
        check(old["withdrawn_day"] is None, "withdrawn", 409)
        if op == "exploited":
            since = b.get("since", day)
            check(since >= old["published_day"], "before_publication", 409)
            check(old["exploited_day"] is None, "already_exploited", 409)
            a = dict(old, exploited_day=since)
            self.flag_day[aid] = day
            if since < day:
                for did, changes in self.transitions.items():
                    if aid in changes:
                        self.adjust_history(did, aid, changes[aid], since, day, -1, None)
                        self.adjust_history(did, aid, changes[aid], since, day, 1, since)
        elif op == "withdrawal":
            a = dict(old, withdrawn_day=day)
        else:
            a = dict(old, amended_day=day, ranges=b.get("ranges", old["ranges"]),
                     severity=b.get("severity", old["severity"]))
        opened = [did for did in self.deployments if (did, aid) in self.open]
        for did in opened:
            self.account(did, aid, day, -1)
        self.advisories[aid] = a
        if op != "exploited":
            self.revisions[aid].append((day, self.sequence, a))
        for did in opened:
            self.open[did, aid] = self.transitions[did][aid][-1] + offset(a)
            self.account(did, aid, day, 1)
        if "ranges" in b or op == "withdrawal":
            p = package_key(a)
            for did, d in self.deployments.items():
                self.update(did, aid, d["packages"].get(p), day)
        return 200, {"advisory": a}

    def adjust_history(self, did, aid, dates, start, arrival, sign, flag):
        """Charge a revised interval to the day we learned of the correction.

        Starting with the original totals for a read day, include each such
        change strictly after that day through the requested knowledge day.
        Only visit moments at which a weight or count can actually change.
        """
        if not dates:
            return
        pair = did, aid
        points = {start}
        points.update(t for t in dates if start < t < arrival)
        revisions = self.revisions[aid]
        for history in (revisions, self.snapshots[did]):
            points.update(r[0] for r in history if start < r[0] < arrival)
        for first, last in self.acceptances.get(pair, ()):
            if start < first < arrival:
                points.add(first)
            if start < last + 1 < arrival:
                points.add(last + 1)
        if flag is not None and start < flag < arrival:
            points.add(flag)
        changes = self.corrections[arrival]
        bounds = sorted(points) + [arrival]
        for left, right in zip(bounds, bounds[1:]):
            n = bisect_right(dates, left)
            if n % 2 == 0:
                continue
            a = revisions[bisect_right(revisions, left, key=lambda r: r[0]) - 1][2]
            late = max(left, dates[n - 1] + offset(a) + 1)
            flagged = flag is not None and flag <= left
            crit = self.settings_at(did, left)["criticality"]
            weight = sign * crit * a["severity"] * (10 if flagged else 1)
            if self.accepted(pair, left) is not None:
                weight, late = 0, right
            delta = changes[left]
            delta[0] += sign
            delta[1] += sign * flagged
            delta[3] += weight
            if late < right:
                changes[late][2] += sign
                changes[late][3] += 4 * weight
            if right < arrival:
                delta = changes[right]
                delta[0] -= sign
                delta[1] -= sign * flagged
                delta[2] -= sign * (late < right)
                delta[3] -= weight * (5 if late < right else 1)

    def backfill(self, did, aid, p, index, day):
        # The inserted scan follows all existing moments on its event day.
        # Only later moments can need replay. Keep the old list for earlier
        # knowledge cutoffs, even if the current opening has disappeared.
        scans = self.scan_log[did]
        revisions = self.revisions[aid]
        pos = bisect_right(revisions, day, key=lambda row: row[0])
        a = revisions[pos - 1][2] if pos else None
        old = self.transitions[did].get(aid, [])
        dates = old[:bisect_right(old, day)]
        for event in merge(scans[index:], revisions[pos:]):
            if len(event) == 4:
                version = event[3].get(p)
            else:
                a = event[2]
            exposed = a is not None and matches(a, version)
            if exposed != len(dates) % 2:
                dates.append(event[0])
        if old == dates:
            return
        key = did, aid
        prior = self.prior[key]
        if not prior or prior[-1][0] != self.day:
            prior.append((self.day, old))
        flag = self.advisories[aid]["exploited_day"]
        self.adjust_history(did, aid, old, day, self.day, -1, flag)
        self.adjust_history(did, aid, dates, day, self.day, 1, flag)
        self.transitions[did][aid] = dates
        if key in self.open:
            self.account(did, aid, self.day, -1)
            del self.open[key]
            self.by_dep[did].remove(aid)
        if len(dates) % 2:
            self.open[key] = dates[-1] + offset(self.advisories[aid])
            self.by_dep[did].add(aid)
            self.account(did, aid, self.day, 1)

    def scan(self, did, b):
        day = b["day"]
        arrival = max(day, self.day)
        pkgs = {package_key(p): p["version"] for p in b["packages"]}
        for p, v in pkgs.items():
            check(number(p[0], v) in self.spellings.get(p, {}), "unknown_release", 409)
        history = self.scan_log[did]
        i = bisect_right(history, day, key=lambda row: row[0])
        old = history[i - 1][3] if i else {}
        history.insert(i, (day, self.sequence, arrival, pkgs))
        self.scans.append((self.sequence, arrival, day, did, MappingProxyType(pkgs)))
        for p in old.keys() | pkgs.keys():
            if old.get(p) != pkgs.get(p):
                for aid in self.by_package.get(p, ()):
                    if day < arrival:
                        self.backfill(did, aid, p, i, day)
                    else:
                        self.update(did, aid, pkgs.get(p), day)
        if i == len(history) - 1:
            self.deployments[did].update(packages=pkgs, last_scan_day=day)
        return 200, self.record(did)

    def apply(self, op, target, b, saved=None):
        day = b["day"]
        earliest = max(self.known_floor, self.day - 14) if op == "scans" else self.day
        check(day >= earliest, "stale_time", 409)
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
        elif op == "acceptances":
            did, aid = b["deployment_id"], b["advisory_id"]
            self.deployment(did, target)
            check((did, aid) in self.open, "not_exposed", 409)
            self.account(did, aid, day, -1)
            history = self.acceptances[did, aid]
            history.append((day, max(history[-1][1], b["until"]) if history else b["until"]))
            self.account(did, aid, day, 1)
            result = 201, {"acceptance": {"deployment_id": did, "advisory_id": aid,
                                          "from": day, "until": b["until"]}}
        elif op == "advisories":
            aid, p = b["advisory_id"], package_key(b)
            check(aid not in self.advisories, "already_exists", 409)
            a = dict(b, ecosystem=p[0], published_day=day, exploited_day=None,
                     amended_day=None, withdrawn_day=None)
            del a["day"]
            self.advisories[aid] = a
            self.revisions[aid].append((day, self.sequence, a))
            self.by_package[p].append(aid)
            for did, d in self.deployments.items():
                self.update(did, aid, d["packages"].get(p), day)
            result = 201, {"advisory": a}
        elif op in ("amendments", "withdrawal", "exploited"):
            result = self.revise(target, op, b)
        elif op == "scans":
            result = self.scan(target, b)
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
            upgrades = policy.choose(self.evidence(day), day, b["slots"]) if saved is None else saved
            rows = tuple(MappingProxyType(u if "ecosystem" in u else dict(u, ecosystem="plain"))
                         for u in upgrades)
            self.plans.append((self.sequence, day, rows))
            self.planned.add(day)
            result = 201, {"plan": dict(b, upgrades=upgrades)}
        self.day = max(day, self.day)
        self.sequence += 1
        return result

    def status_at(self, did, aid, day, known):
        dates = self.transitions.get(did, {}).get(aid, ())
        if known < self.day:
            prior = self.prior.get((did, aid), ())
            j = bisect_right(prior, known, key=lambda row: row[0])
            if j < len(prior):
                dates = prior[j][1]
        n = bisect_right(dates, day)
        if not n % 2:
            return None
        revisions = self.revisions[aid]
        j = bisect_right(revisions, day, key=lambda row: row[0])
        a = revisions[j - 1][2]
        opened = dates[n - 1]
        flag = self.advisories[aid]["exploited_day"]
        exploited = flag is not None and flag <= day and self.flag_day[aid] <= known
        return opened, opened + offset(a), a["severity"], exploited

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
        day, known = self.cutoffs(q)
        rows = []
        for i in [did] if did else sorted(self.deployments):
            d = self.at(i, day, known)
            via = None
            if i < after[0] or (team and d["team_id"] != team):
                continue
            ids = self.by_dep.get(i, ()) if day == self.day else self.transitions.get(i, {})
            for aid in sorted(ids):
                if (i, aid) <= after:
                    continue
                a = self.advisories[aid]
                if eco and a["ecosystem"] != eco:
                    continue
                status = self.status_at(i, aid, day, known)
                if status is None:
                    continue
                opened, due, _, exploited = status
                until = self.accepted((i, aid), day)
                if len(rows) == int(lim):
                    return dict(exposures=rows, has_more=True)
                if via is None:
                    via = self.roots(d["packages"])
                p = package_key(a)
                rows.append(dict(deployment_id=i, advisory_id=aid, ecosystem=p[0], package=p[1],
                                 version=d["packages"][p], opened_day=opened,
                                 fix_by=due, via=via[p], exploited=exploited,
                                 accepted_until=until, overdue=until is None and day > due))
        return dict(exposures=rows, has_more=False)

    def summary(self, day=None, known=None):
        # Deltas represent each day as it was known at its close. Only late
        # scans and backdated flags can change that historical contribution.
        known = self.day if known is None else known
        day = self.day if day is None else day
        total = overdue = exploited = risk = 0
        for date, (count, flags, late, weight) in self.deltas.items():
            if date <= day:
                total += count
                exploited += flags
                overdue += late
                risk += weight
        for arrived, changes in self.corrections.items():
            if day < arrived <= known:
                for date, (count, flags, late, weight) in changes.items():
                    if date <= day:
                        total += count
                        exploited += flags
                        overdue += late
                        risk += weight
        return dict(day=day, open_exposures=total, overdue=overdue, exploited_open=exploited, risk=risk)
