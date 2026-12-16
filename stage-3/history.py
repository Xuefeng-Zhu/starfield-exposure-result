"""End-of-day projections reconstructed from the same durable command stream."""

from bisect import bisect_right
from collections import defaultdict
import re

from validation import require


class History:
    def __init__(self, deployments):
        self.floor = 0
        self.records = {name: [(0, dep.copy(), {})] for name, dep in deployments.items()}
        self.opening_days = {}
        self.deltas = defaultdict(lambda: [0, 0, 0, 0])

    def query_day(self, params, current):
        if "as_of" not in params:
            return current
        text = params["as_of"]
        require(re.fullmatch("[0-9]+", text))
        digits = text.lstrip("0") or "0"
        require(len(digits) <= len(str(current)))
        day = int(digits)
        require(self.floor <= day <= current)
        return day

    def change_openings(self, name, day):
        # Copy on the first transition each day. Following changes can
        # update this same day's map without changing earlier snapshots.
        versions = self.records[name]
        _, dep, active = versions[-1]
        if self.opening_days.get(name) != day:
            active = active.copy()
            self.opening_days[name] = day
            self.save(day, dep, active)
        return active

    def save(self, day, dep, openings=None):
        # Settings and scan lists are replaced wholesale. Same-day writes coalesce.
        versions = self.records[dep["deployment_id"]]
        previous, _, active = versions[-1]
        row = (day, dep.copy(), active if openings is None else openings)
        if previous == day:
            versions[-1] = row
        else:
            versions.append(row)

    def at(self, name, day):
        versions = self.records[name]
        i = bisect_right(versions, day, key=lambda row: row[0])
        return versions[i - 1][1:]

    def adjust(self, day, due, risk, count=0, flags=0):
        # Each contribution earns its base weight now and another 4x when
        # overdue. A closure cancels both, even if overdue lies in the future.
        now = self.deltas[day]
        now[0] += count
        now[1] += flags
        now[3] += risk
        late = self.deltas[max(day, due + 1)]
        late[2] += count
        late[3] += 4 * risk

    def summary(self, day):
        opened = exploited = overdue = risk = 0
        for when, (n, f, late, weight) in self.deltas.items():
            if when <= day:
                opened += n
                exploited += f
                overdue += late
                risk += weight
        return dict(day=day, open_exposures=opened, overdue=overdue,
                    exploited_open=exploited, risk=risk)
