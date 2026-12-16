"""Sparse end-of-day views. Each live advisory has a permanent bit number."""
from bisect import bisect_right, insort_right
from operator import attrgetter, itemgetter

from versions import key, version


def allowance(severity):
    if severity >= 90:
        return 7
    if severity >= 70:
        return 30
    if severity >= 40:
        return 90
    return 180


def covers(ranges, order):
    return any((lo is None or lo <= order) and (hi is None or order < hi)
               for lo, hi in ranges)


def until(intervals, day):
    i = bisect_right(intervals, day, key=itemgetter(0))
    if i and intervals[i-1][1] >= day:
        return intervals[i-1][1]



def provenance(catalog, spellings):
    edges = {}
    for name, v in spellings.items():
        package = catalog[name]
        edges[name] = package.needs[package.released(v)].keys() & spellings.keys()
    roots = set(edges).difference(*edges.values())
    via = {p: [] for p in edges}
    for root in sorted(roots):
        seen = set()
        stack = [root]
        while stack:
            p = stack.pop()
            if p not in seen:
                seen.add(p)
                via[p].append(root[1])
                stack.extend(edges[p])
    return via


class View:
    """Advisories grouped by their deadline on this date."""
    __slots__ = ("day", "record", "held", "due", "inventory")

    def __init__(self, day, record):
        self.day = day
        self.record = record
        self.held = 0
        self.due = {}
        self.inventory = None

    def inventory_at(self, catalog):
        if self.inventory is None:
            versions = {key(p): p["version"] for p in self.record["packages"]}
            self.inventory = versions, provenance(catalog, versions)
        return self.inventory

    def add(self, bit, due):
        self.held |= bit
        self.due[due] = self.due.get(due, 0) | bit

    def remove(self, bit, due):
        self.held ^= bit
        self.due[due] ^= bit
        if not self.due[due]:
            del self.due[due]


class Timeline:
    def __init__(self):
        self.views = {}
        self.bits = {}
        self.ecosystems = {}
        self.severity = [(0, [0] * 7)]
        self.flags = []
        self.ordered = []
        self.revisions = {}
        self.feed = []
        self.local = {}
        self.before = {}
        self.acceptances = {}

    def revise(self, moment, advisory):
        day, _ = moment
        aid = advisory["advisory_id"]
        eco = advisory["ecosystem"]
        if aid not in self.bits:
            self.bits[aid] = 1 << len(self.bits)
            self.ordered = sorted(self.bits)
            self.ecosystems[eco] = self.ecosystems.get(eco, 0) | self.bits[aid]
        bit = self.bits[aid]
        if self.severity[-1][0] != day:
            self.severity.append((day, self.severity[-1][1].copy()))
        planes = self.severity[-1][1]
        for i in range(7):
            if advisory["severity"] & (1 << i):
                planes[i] |= bit
            else:
                planes[i] &= ~bit
        ranges = [] if advisory["withdrawn_day"] is not None else advisory["ranges"]
        bounds = [(r["introduced"] and version(eco, r["introduced"]),
                   r["fixed"] and version(eco, r["fixed"])) for r in ranges]
        revision = (moment, bounds, allowance(advisory["severity"]))
        self.revisions.setdefault(aid, []).append(revision)
        self.feed.append((moment, "revision", (aid, key(advisory), revision)))
        return ranges

    def revision(self, aid, moment):
        changes = self.revisions[aid]
        i = bisect_right(changes, moment, key=itemgetter(0))
        return changes[i-1] if i else None

    def flag(self, aid, day, since):
        self.flags.append((day, since, self.bits[aid]))

    def flagged(self, day, known):
        return sum(bit for learned, since, bit in self.flags if learned <= known and since <= day)

    def accept(self, did, aid, day, end):
        intervals = self.acceptances.setdefault(did, {}).setdefault(aid, [])
        # Starts are monotone. Only a new maximum can change a future answer.
        if not intervals or end > intervals[-1][1]:
            intervals.append((day, end))

    def accepted(self, did, day):
        return {aid: end for aid, entries in self.acceptances.get(did, {}).items()
                if (end := until(entries, day)) is not None}

    def edit(self, did, day):
        views = self.views[did]
        last = views[-1]
        if last.day == day:
            return last
        view = View(day, last.record)
        view.held = last.held
        view.due = last.due.copy()
        view.inventory = last.inventory
        views.append(view)
        return view

    def at(self, did, day, known=None):
        views = self.views[did]
        if known is not None and did in self.before:
            prior = self.before[did]
            i = bisect_right(prior, known, key=itemgetter(0))
            if i < len(prior):
                views = prior[i][1]
        if views[-1].day <= day:
            return views[-1]
        return views[bisect_right(views, day, key=attrgetter("day")) - 1]

    def correct(self, fleet, did, moment):
        """Insert a late scan after its day's last moment, then replay the suffix."""
        day, _ = moment
        prior = self.before.setdefault(did, [])
        views = self.views[did]
        # The first correction learned at this high-water day saves a snapshot
        # for earlier knowledge cuts. Subsequent changes use new view objects.
        if not prior or prior[-1][0] != fleet.day:
            prior.append((fleet.day, views))
        last = self.at(did, day)
        self.views[did] = views[:bisect_right(views, day-1, key=attrgetter("day"))]
        view = View(day, last.record)
        view.held, view.due = last.held, last.due.copy()
        self.views[did].append(view)
        held = fleet.open[did] = {}
        for aid, bit in self.bits.items():
            if bit & last.held:
                due = next(d for d, bits in last.due.items() if bits & bit)
                held[aid] = due - self.revision(aid, moment)[2], due

        events = self.local[did]
        start = bisect_right(events, moment, key=itemgetter(0)) - 1
        feed_start = bisect_right(self.feed, moment, key=itemgetter(0))
        for at, op, payload in sorted(events[start:] + self.feed[feed_start:], key=itemgetter(0)):
            date = at[0]
            if op == "revision":
                aid, name, (_, ranges, delay) = payload
                fleet.revise_one(did, aid, name, ranges, delay, date)
                continue
            view = self.edit(did, date)
            if op == "settings":
                view.record = dict(view.record, **payload)
                continue
            versions, packages = payload
            fleet.running[did] = versions
            view.record = dict(view.record, last_scan_day=date, packages=packages)
            view.inventory = None
            # At a scan only pairs matching immediately before and after
            # keep their original opening, including same-day transitions.
            current = {}
            view.held, view.due = 0, {}
            for name, v in versions.items():
                order = version(name[0], v)
                for aid in fleet.catalog[name].ranges:
                    revision = self.revision(aid, at)
                    if revision and covers(revision[1], order):
                        opened = held[aid][0] if aid in held else date
                        due = opened + revision[2]
                        current[aid] = opened, due
                        view.add(self.bits[aid], due)
            held = fleet.open[did] = current
        fleet.deployments[did] = self.views[did][-1].record

    def remember(self, did, moment, op, payload):
        insort_right(self.local.setdefault(did, []), (moment, op, payload), key=itemgetter(0))

    def summary(self, day, known):
        flags = self.flagged(day, known)
        planes = self.severity[bisect_right(self.severity, day, key=itemgetter(0))-1][1]

        def points(mask):
            if not mask:
                return 0
            return sum((mask & plane).bit_count() << i for i, plane in enumerate(planes))

        count = overdue = exploited = risk = 0
        for did in self.views:
            view = self.at(did, day, known)
            held = view.held
            if not held:
                continue
            count += held.bit_count()
            exploited += (held & flags).bit_count()
            if did in self.acceptances:
                held &= ~sum(self.bits[a] for a in self.accepted(did, day))
            late = held & sum(bits for due, bits in view.due.items() if day > due)
            overdue += late.bit_count()
            total = points(held) + 9 * points(held & flags) + 4 * points(late) + 36 * points(late & flags)
            risk += total * view.record["criticality"]
        return dict(day=day, open_exposures=count, overdue=overdue,
                    exploited_open=exploited, risk=risk)
