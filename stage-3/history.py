"""End-of-day projections and the dependency graph of one installation."""
from bisect import bisect_right
import re
from urllib.parse import parse_qs

from contract import require
from versions import key


class Timeline:
    """Keep only the final state of a changed day. Gaps inherit the prior value."""

    def __init__(self, initial):
        self.days = [0]
        self.values = [initial]

    def record(self, day, value):
        if day == self.days[-1]:
            self.values[-1] = value
        else:
            self.days.append(day)
            self.values.append(value)

    def at(self, day):
        return self.values[bisect_right(self.days, day) - 1]

    def writable(self, day):
        if day != self.days[-1]:
            self.record(day, self.values[-1].copy())
        return self.values[-1]


def read_day(query, floor, today):
    params = parse_qs(query, keep_blank_values=True) if isinstance(query, str) else query
    if "as_of" not in params:
        return today
    values = params["as_of"]
    require(len(values) == 1 and re.fullmatch("[0-9]+", values[0]))
    day = int(values[0])
    require(floor <= day <= today)
    return day


def roots(running, published, requires):
    """An installed edge exists even if its version constraint is broken."""
    graph = {}
    top = set(running)
    for pkg, scanned in running.items():
        eco, name = pkg
        released = published[eco, name, key(eco, scanned)]
        edges = [(eco, r["package"]) for r in requires[eco, name, released]
                 if (eco, r["package"]) in running]
        graph[pkg] = edges
        top.difference_update(edges)

    via = {pkg: [] for pkg in running}
    for root in sorted(top):
        pending = [root]
        seen = set()
        while pending:
            node = pending.pop()
            if node not in seen:
                seen.add(node)
                via[node].append(root[1])
                pending.extend(graph[node])
    return via


class RiskLedger:
    """Sparse daily deltas. Opening an exposure schedules its overdue multiplier.

    Changes apply only from their effective day. Closing before the deadline
    cancels the scheduled delta. Closing afterwards removes the full weight.
    Summing the deltas through a day also covers gaps without any requests.
    """

    def __init__(self):
        self.changes = {}

    def change(self, day, fix, weight, count=0, flagged=0):
        # The four components are open, overdue, exploited and total risk.
        now = self.changes.setdefault(day, [0, 0, 0, 0])
        now[0] += count
        now[2] += flagged
        if day > fix:
            now[1] += count
            now[3] += 5 * weight
        else:
            now[3] += weight
            late = self.changes.setdefault(fix + 1, [0, 0, 0, 0])
            late[1] += count
            late[3] += 4 * weight

    def totals(self, day):
        count = late = flagged = risk = 0
        for start, (n, overdue, exploited, weight) in self.changes.items():
            if start <= day:
                count += n
                late += overdue
                flagged += exploited
                risk += weight
        return dict(day=day, open_exposures=count, overdue=late, exploited_open=flagged, risk=risk)
