"""Sparse end-of-day views. Each live advisory has a permanent bit number."""
from bisect import bisect_right
from operator import attrgetter

from versions import key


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
    """An exposure's severity is immutable, so its due date identifies its opening."""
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
        self.severity = [0] * 7
        self.flags = [(0, 0)]
        self.ordered = []

    def publish(self, aid, advisory):
        bit = 1 << len(self.bits)
        self.bits[aid] = bit
        self.ordered = sorted(self.bits)
        eco = advisory["ecosystem"]
        self.ecosystems[eco] = self.ecosystems.get(eco, 0) | bit
        for i in range(7):
            if advisory["severity"] & (1 << i):
                self.severity[i] |= bit
        return bit

    def flag(self, aid, day):
        self.flags.append((day, self.flags[-1][1] | self.bits[aid]))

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

    def at(self, did, day):
        views = self.views[did]
        if views[-1].day <= day:
            return views[-1]
        return views[bisect_right(views, day, key=attrgetter("day")) - 1]

    def points(self, mask):
        if not mask:
            return 0
        return sum((mask & plane).bit_count() << i for i, plane in enumerate(self.severity))

    def summary(self, day):
        flags = self.flags[bisect_right(self.flags, day, key=lambda x: x[0]) - 1][1]
        count = overdue = exploited = risk = 0
        for did in self.views:
            view = self.at(did, day)
            held = view.held
            if not held:
                continue
            late = sum(bits for due, bits in view.due.items() if day > due)
            flagged = held & flags
            count += held.bit_count()
            overdue += late.bit_count()
            exploited += flagged.bit_count()
            # (1 + 9 * exploited) * (1 + 4 * overdue) includes both premiums.
            points = (self.points(held) + 9 * self.points(flagged)
                      + 4 * self.points(late) + 36 * self.points(late & flagged))
            risk += points * view.record["criticality"]
        return dict(day=day, open_exposures=count, overdue=overdue,
                    exploited_open=exploited, risk=risk)
