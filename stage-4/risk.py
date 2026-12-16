"""Index open advisories by deadline for bulk scoring and summary queries."""
from bisect import bisect_right
from collections import defaultdict


class Risk:
    def __init__(self):
        self.bit = {}
        self.exploited = 0
        self.ids = []
        self.episodes = defaultdict(dict)
        self.deadlines = defaultdict(lambda: defaultdict(dict))
        # Each bit plane represents one binary digit of severity. Intersection
        # counts sum the exact severities of an arbitrary set of advisories.
        self.planes = [0] * 7
        self.dates = []
        self.values = []

    def publish(self, aid, severity, day=0):
        if aid not in self.bit:
            self.ids.append(aid)
            self.bit[aid] = 1 << len(self.bit)
        mask = self.bit[aid]
        for i in range(len(self.planes)):
            if severity & (1 << i):
                self.planes[i] |= mask
            else:
                self.planes[i] &= ~mask
        if not self.dates or self.dates[-1] != day:
            self.dates.append(day)
            self.values.append(None)
        self.values[-1] = tuple(self.planes)

    def add(self, d, package, aid, episode):
        _, due = episode
        groups = self.episodes[d]
        groups[episode] = groups.get(episode, 0) | self.bit[aid]
        dates = self.deadlines[d][package]
        dates[due] = dates.get(due, 0) | self.bit[aid]

    def remove(self, d, package, aid, episode):
        _, due = episode
        groups = self.episodes[d]
        groups[episode] &= ~self.bit[aid]
        if not groups[episode]:
            del groups[episode]
        dates = self.deadlines[d][package]
        dates[due] &= ~self.bit[aid]
        if not dates[due]:
            del dates[due]
        if not dates:
            del self.deadlines[d][package]

    def severity(self, mask, planes):
        return sum((mask & plane).bit_count() << i for i, plane in enumerate(planes))

    def weight(self, mask, flags=None, planes=None):
        if not mask:
            return 0
        planes = self.planes if planes is None else planes
        flags = self.exploited if flags is None else flags
        return self.severity(mask, planes) + 9 * self.severity(mask & flags, planes)

    def summary(self, day, deployments, history, flags, known):
        i = bisect_right(self.dates, day)
        planes = self.values[i - 1] if i else ()
        total = late = flagged = risk = 0
        for d, row in deployments.items():
            past = history.at(d, day, known)
            if past:
                row = past.row
                dates = ((episode[1], mask) for episode, mask in past.groups)
            else:
                dates = (pair for group in self.deadlines.get(d, {}).values()
                         for pair in group.items())
            active = overdue = 0
            for due, mask in dates:
                active |= mask
                if day > due:
                    overdue |= mask
            total += active.bit_count()
            excluded = history.accepted(d, day, self.bit)
            overdue &= ~excluded
            late += overdue.bit_count()
            flagged += (active & flags).bit_count()
            risk += row["criticality"] * (
                self.weight(active & ~excluded, flags, planes) + 4 * self.weight(overdue, flags, planes))
        return dict(day=day, open_exposures=total, overdue=late,
                    exploited_open=flagged, risk=risk)
