"""End-of-day reads use earlier records only for deployments which changed."""
from bisect import bisect_right
from collections import defaultdict
from typing import NamedTuple

from versions import version


def origins(inventory, needs):
    # An edge exists even if the installed version fails the required range.
    edges = {p: inventory.keys() & needs.get((p, version(p[0], v)), {}).keys()
             for p, v in inventory.items()}
    roots = set(inventory).difference(*edges.values())
    result = {p: [] for p in inventory}
    for root in sorted(roots):
        pending = [root]
        visited = set()
        while pending:
            p = pending.pop()
            if p not in visited:
                visited.add(p)
                result[p].append(root[1])
                pending.extend(edges[p])
    return result


class Record(NamedTuple):
    row: dict
    inventory: dict
    via: dict
    opened: dict
    deadlines: tuple


class History:
    def __init__(self):
        self.floor = 0
        self.starts = defaultdict(list)
        self.versions = defaultdict(list)

    def before(self, fleet, d, day):
        # Save at most one predecessor per deployment and effective day.
        if day == 0 or (self.starts[d] and self.starts[d][-1] == day):
            return
        self.starts[d].append(day)
        dates = {}
        for group in fleet.risk.deadlines.get(d, {}).values():
            for due, mask in group.items():
                dates[due] = dates.get(due, 0) | mask
        self.versions[d].append(Record(fleet.deployments[d].copy(), fleet.inventory[d],
                                       fleet.via[d], fleet.open[d].copy(), tuple(dates.items())))

    def at(self, d, day):
        transitions = self.starts.get(d, ())
        i = bisect_right(transitions, day)
        return self.versions[d][i] if i < len(transitions) else None
