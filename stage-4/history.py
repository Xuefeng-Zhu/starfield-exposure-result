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

    def prefix(self, day):
        end = bisect_right(self.days, day)
        line = Timeline(None)
        line.days = self.days[:end]
        line.values = self.values[:end]
        return line


def read_day(query, floor, today):
    params = parse_qs(query, keep_blank_values=True) if isinstance(query, str) else query
    if "as_of" not in params:
        return today
    values = params["as_of"]
    require(len(values) == 1 and re.fullmatch("[0-9]+", values[0]))
    day = int(values[0])
    require(floor <= day <= today)
    return day


def read_dates(params, floor, known_floor, today):
    day = read_day(params, floor, today)
    if "known" not in params:
        return day, today
    require("as_of" in params)
    known = read_day({"as_of": params["known"]}, max(day, known_floor), today)
    return day, known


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
