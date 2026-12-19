"""Aggregate many deployments using one bit per advisory."""


def delay(severity):
    return 7 if severity >= 90 else 30 if severity >= 70 else 90 if severity >= 40 else 180


def flagged(advisory, day, known, reported):
    since = advisory["exploited_day"]
    return since is not None and since <= day and reported[advisory["advisory_id"]] <= known


class Weights:
    """Build daily weights once, then sum them in parallel across open ids."""
    def __init__(self, day, known, advisories, severities, bits, reported):
        self.day = day
        self.exploited = 0
        bands = {}
        # Risk per unit of criticality before lateness is at most 1,000.
        self.planes = [0] * 10
        for aid, advisory in advisories.items():
            if advisory["published_day"] > day:
                continue
            bit = bits[aid]
            severity = severities[aid].at(day)
            gap = delay(severity)
            bands[gap] = bands.get(gap, 0) | bit
            weight = severity
            if flagged(advisory, day, known, reported):
                self.exploited |= bit
                weight *= 10
            while weight:
                unit = weight & -weight
                self.planes[unit.bit_length() - 1] |= bit
                weight -= unit
        self.bands = bands
        self.count = self.late = self.flags = self.risk = 0

    def add(self, state, criticality, accepted):
        self.count += state.mask.bit_count()
        self.flags += (state.mask & self.exploited).bit_count()
        active = state.mask & ~accepted
        if not active:
            return
        overdue = 0
        for opened, mask in state.opened.items():
            age = self.day - opened
            for gap, band in self.bands.items():
                if age > gap:
                    overdue |= mask & band
        overdue &= active
        self.late += overdue.bit_count()
        # At each binary place count the set bits once, plus four more
        # times for overdue exposures. This keeps summation exact.
        value = sum(((active & plane).bit_count() + 4 * (overdue & plane).bit_count()) << i
                    for i, plane in enumerate(self.planes) if plane)
        self.risk += criticality * value

    def totals(self):
        return dict(day=self.day, open_exposures=self.count, overdue=self.late,
                    exploited_open=self.flags, risk=self.risk)
