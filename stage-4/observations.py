"""Track the installed packages and opening days in event and receipt order."""
from bisect import bisect_right, insort
from heapq import merge
from typing import NamedTuple

from history import Timeline
from versions import key


def affected(version, ranges):
    return any((lo is None or version >= lo) and (hi is None or version < hi)
               for lo, hi in ranges)


def mask_at(running, coverage, day):
    """One bit per advisory. Only a scan may arrive out of event order,
    so a scan's mask at its own moment never changes after receipt.
    """
    mask = 0
    for pkg, text in running.items():
        version = key(pkg[0], text)
        for bit, history in coverage.get(pkg, {}).items():
            if affected(version, history.at(day)):
                mask |= bit
    return mask


class Position(NamedTuple):
    scan_day: int | None
    running: dict
    mask: int
    opened: dict  # opening day -> mask of exposures still open

    def change(self, day, mask, running=None):
        groups = self.opened
        if mask != self.mask:
            groups = {d: bits & mask for d, bits in groups.items() if bits & mask}
            added = mask & ~self.mask
            if added:
                groups[day] = groups.get(day, 0) | added
        if running is None:
            return Position(self.scan_day, self.running, mask, groups)
        return Position(day, running, mask, groups)

    def revise(self, day, pkg, bit, ranges):
        if pkg not in self.running:
            return self
        matches = affected(key(pkg[0], self.running[pkg]), ranges)
        if matches == bool(self.mask & bit):
            return self
        return self.change(day, self.mask ^ bit)

    def start(self, bit):
        return next(d for d, bits in self.opened.items() if bits & bit)


class Observations:
    """Each receipt-day version references an end-of-day timeline.

    On-time writes only extend a timeline. Backdated scans preserve the
    prior version for known queries and replay just the corrected suffix.
    """
    def __init__(self):
        self.scans = []
        self.versions = Timeline(Timeline(Position(None, {}, 0, {})))

    def at(self, day, known):
        return self.versions.at(known).at(day)

    @property
    def current(self):
        return self.versions.values[-1].values[-1]

    def revise(self, day, pkg, bit, ranges):
        old = self.current
        new = old.revise(day, pkg, bit, ranges)
        if new is not old:
            self.versions.values[-1].record(day, new)

    def scan(self, day, seq, running, mask, today, revisions):
        insort(self.scans, (day, seq, (running, mask)))
        line = self.versions.values[-1]
        state = line.at(day).change(day, mask, running)
        if day >= today:
            line.record(day, state)
            return

        # The inserted scan comes after all previous moments on its day.
        # Preserve every subsequent moment, including intraday close/reopen.
        line = line.prefix(day)
        self.versions.record(today, line)
        line.record(day, state)
        scans = self.scans[bisect_right(self.scans, (day, seq + 1)):]
        feed = revisions[bisect_right(revisions, (day, seq + 1)):]
        for when, _, event in merge(scans, feed):
            if len(event) == 2:
                versions, mask = event
                state = state.change(when, mask, versions)
            else:
                updated = state.revise(when, *event)
                if updated is state:
                    continue
                state = updated
            line.record(when, state)
