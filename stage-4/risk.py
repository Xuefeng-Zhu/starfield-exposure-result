"""Index open advisories by deadline for bulk scoring and summary queries."""
from collections import defaultdict


class Risk:
    def __init__(self):
        self.bit = {}
        self.exploited = 0
        self.deadlines = defaultdict(lambda: defaultdict(dict))
        # Each bit plane represents one binary digit of severity. Intersection
        # counts sum the exact severities of an arbitrary set of advisories.
        self.planes = [0] * 7

    def publish(self, aid, severity):
        mask = self.bit[aid] = 1 << len(self.bit)
        for i in range(len(self.planes)):
            if severity & (1 << i):
                self.planes[i] |= mask

    def add(self, d, package, aid, due):
        dates = self.deadlines[d][package]
        dates[due] = dates.get(due, 0) | self.bit[aid]

    def remove(self, d, package, aid, due):
        dates = self.deadlines[d][package]
        dates[due] &= ~self.bit[aid]
        if not dates[due]:
            del dates[due]
        if not dates:
            del self.deadlines[d][package]

    def severity(self, mask):
        return sum((mask & plane).bit_count() << i for i, plane in enumerate(self.planes))

    def weight(self, mask, flags=None):
        if not mask:
            return 0
        return self.severity(mask) + 9 * self.severity(mask & (self.exploited if flags is None else flags))

    def summary(self, day, deployments, history, flags):
        total = late = flagged = risk = 0
        for d, row in deployments.items():
            past = history.at(d, day)
            if past:
                row = past.row
                dates = past.deadlines
            else:
                dates = (pair for group in self.deadlines.get(d, {}).values()
                         for pair in group.items())
            active = overdue = 0
            for due, mask in dates:
                active |= mask
                if day > due:
                    overdue |= mask
            total += active.bit_count()
            late += overdue.bit_count()
            flagged += (active & flags).bit_count()
            risk += row["criticality"] * (
                self.weight(active, flags) + 4 * self.weight(overdue, flags))
        return dict(day=day, open_exposures=total, overdue=late,
                    exploited_open=flagged, risk=risk)
