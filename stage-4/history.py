from array import array
from bisect import bisect_right


class RiskTotals:
    """Track current totals and the changes due on each first overdue day."""

    def __init__(self, day):
        self.day = day
        self.count = self.overdue = self.exploited = self.risk = 0
        self.expirations = {}

    def schedule(self, day, overdue, risk):
        if day <= self.day:
            self.overdue += overdue
            self.risk += risk
            return
        prior_count, prior_risk = self.expirations.get(day, (0, 0))
        next_count, next_risk = prior_count + overdue, prior_risk + risk
        if next_count or next_risk:
            self.expirations[day] = (next_count, next_risk)
        else:
            self.expirations.pop(day, None)

    def update(self, count, criticality, severity, exploited, fix_by, accepted_until=None):
        starts = self.day if accepted_until is None else max(self.day, accepted_until + 1)
        late = starts > fix_by
        base = count * criticality * severity * (10 if exploited else 1)
        self.count += count
        self.exploited += count if exploited else 0
        if late:
            self.schedule(starts, count, 5 * base)
        else:
            self.schedule(starts, 0, base)
            self.schedule(fix_by + 1, count, 4 * base)

    def advance(self, day):
        for due in list(self.expirations):
            if due <= day:
                count, risk = self.expirations.pop(due)
                self.overdue += count
                self.risk += risk
        self.day = day

    def summary(self):
        return {
            "day": self.day,
            "open_exposures": self.count,
            "overdue": self.overdue,
            "exploited_open": self.exploited,
            "risk": self.risk,
        }

    def snapshot(self):
        ends = []
        subtotals = [(self.overdue, self.risk)]
        for day, (count, risk) in sorted(self.expirations.items()):
            ends.append(day)
            overdue, total_risk = subtotals[-1]
            subtotals.append((overdue + count, total_risk + risk))
        return self.count, self.exploited, ends, subtotals


class DailyRecords:
    """Retain the last observation at each day, including same-day replacement."""

    def __init__(self, day, record):
        self.days = [day]
        self.records = [record]

    def record(self, day, value):
        if self.days[-1] == day:
            self.records[-1] = value
        else:
            self.days.append(day)
            self.records.append(value)

    def at(self, day):
        return self.records[bisect_right(self.days, day) - 1]


class FleetHistory:
    def __init__(self, floor, deployments, exposures, risk):
        self.settings = {
            key: DailyRecords(floor, (deployment.criticality, deployment.windows))
            for key, deployment in deployments.items()
        }
        first_open_days = {
            start for current in exposures.values() for start, _fix_by in current.values()
        }
        self.days = sorted(first_open_days | {floor})
        codes = {day: code for code, day in enumerate(self.days)}
        # Even positions open an exposure and odd positions close it. Keeping
        # indices into a shared day list makes timeline storage independent of
        # the size of the exact integers accepted as days.
        self.exposures = {
            key: {advisory: array("I", (codes[start],)) for advisory, (start, _) in current.items()}
            for key, current in exposures.items()
        }
        self.risk = DailyRecords(risk.day, risk.snapshot())

    def transition(self, deployment, closing, opening, day):
        if not closing and not opening:
            return
        if self.days[-1] != day:
            self.days.append(day)
        code = len(self.days) - 1
        timelines = self.exposures[deployment]
        for advisory in closing:
            timelines[advisory].append(code)
        for advisory in opening:
            if advisory in timelines:
                timelines[advisory].append(code)
            else:
                timelines[advisory] = array("I", (code,))

    def day_code(self, day):
        return bisect_right(self.days, day) - 1

    def opened_at(self, timeline, day_code):
        position = bisect_right(timeline, day_code) - 1
        return self.days[timeline[position]] if position % 2 == 0 else None

    def summary(self, day):
        count, exploited, ends, subtotals = self.risk.at(day)
        overdue, risk = subtotals[bisect_right(ends, day)]
        return {
            "day": day,
            "open_exposures": count,
            "overdue": overdue,
            "exploited_open": exploited,
            "risk": risk,
        }
