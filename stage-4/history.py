"""End-of-day projections and the prior views displaced by backdated scans."""

from bisect import bisect_right, insort
from collections import defaultdict
from operator import itemgetter
import re

from policy import fix_by
from validation import require

first = itemgetter(0)


class Openings:
    """One bit per advisory, grouped by the first day of continuous coverage."""

    def __init__(self, previous=None):
        self.bits = previous.bits if previous else 0
        self.groups = previous.groups.copy() if previous else {}

    def transition(self, day, removed, added):
        if removed:
            self.bits &= ~removed
            for started in list(self.groups):
                self.groups[started] &= ~removed
                if not self.groups[started]:
                    del self.groups[started]
        if added:
            self.bits |= added
            self.groups[day] = self.groups.get(day, 0) | added

    def pairs(self, ids, mask):
        for started, bits in self.groups.items():
            bits &= mask
            while bits:
                bit = bits & -bits
                yield ids[bit.bit_length() - 1], started
                bits ^= bit


def parse_day(text, low, high):
    require(re.fullmatch("[0-9]+", text))
    digits = text.lstrip("0") or "0"
    require(len(digits) <= len(str(high)))
    day = int(digits)
    require(low <= day <= high)
    return day


class History:
    def __init__(self, deployments):
        self.floor = self.knowledge_floor = 0
        self.records = {name: [(0, dep.copy(), Openings())] for name, dep in deployments.items()}
        self.archived = defaultdict(list)
        self.opening_days = {}
        self.edits = defaultdict(list)
        self.feed = []
        self.revisions = defaultdict(list)
        self.bits = {}
        self.ids = []
        self.flags = {}
        self.acceptances = defaultdict(dict)

    def query_day(self, params, current):
        if "as_of" not in params:
            return current
        return parse_day(params["as_of"], self.floor, current)

    def view(self, params, current):
        day = self.query_day(params, current)
        if "known" not in params:
            return day, current
        require("as_of" in params)
        return day, parse_day(params["known"], max(day, self.knowledge_floor), current)

    def change_openings(self, name, day):
        # Copy on the first transition each day. Later changes update this
        # same day's map without changing earlier snapshots.
        _, dep, active = self.records[name][-1]
        if self.opening_days.get(name) != day:
            active = Openings(active)
            self.opening_days[name] = day
            self.save(day, dep, active)
        return active

    def current(self, name):
        return self.records[name][-1][2]

    def save(self, day, dep, openings=None):
        versions = self.records[dep["deployment_id"]]
        previous, _, active = versions[-1]
        row = (day, dep.copy(), active if openings is None else openings)
        if previous == day:
            versions[-1] = row
        else:
            versions.append(row)

    def at(self, name, day, known=None):
        versions = self.records[name]
        if known is not None and name in self.archived:
            # The first correction received after the cutoff retained the
            # projection visible immediately before that correction.
            saved = self.archived[name]
            i = bisect_right(saved, known, key=first)
            if i < len(saved):
                versions = saved[i][1]
        return versions[bisect_right(versions, day, key=first) - 1][1:]

    def add_revision(self, moment, advisory):
        adj = advisory["advisory_id"]
        if adj not in self.bits:
            self.bits[adj] = 1 << len(self.bits)
            self.ids.append(adj)
        self.revisions[adj].append((moment, advisory))
        self.feed.append((moment, "coverage", advisory))

    def revision(self, adj, moment):
        versions = self.revisions[adj]
        i = bisect_right(versions, moment, key=first)
        return versions[i - 1][1] if i else None

    def record_edit(self, name, moment, action, data):
        events = self.edits[name]
        # Earlier edits have already been incorporated into snapshots and
        # cannot be revisited by any subsequent 14-day correction.
        cutoff = bisect_right(events, (moment[0] - 15, float("inf")), key=first)
        if cutoff:
            del events[:cutoff]
        insort(events, (moment, action, data))

    def rewind(self, name, moment, received):
        # A new scan is last among requests for its effective day. Keep the
        # old timeline once per arrival day and replay only the changed tail.
        day = moment[0]
        saved = self.archived[name]
        versions = self.records[name]
        if not saved or saved[-1][0] != received:
            saved.append((received, versions))
        self.records[name] = versions[:bisect_right(versions, day, key=first)]
        self.opening_days.pop(name, None)
        local = self.edits[name]
        later = local[bisect_right(local, moment, key=first):]
        later.extend(self.feed[bisect_right(self.feed, moment, key=first):])
        later.sort(key=first)
        return later

    def accept(self, name, adj, day, until):
        # Only a new maximum can affect an answer on or after this day.
        spans = self.acceptances[name].setdefault(adj, [])
        if not spans or until > spans[-1][1]:
            spans.append((day, until))

    def accepted(self, name, adj, day):
        spans = self.acceptances.get(name, {}).get(adj)
        if spans:
            i = bisect_right(spans, day, key=first)
            if i and spans[i - 1][1] >= day:
                return spans[i - 1][1]
        return None

    def exploited(self, adj, day, known):
        return adj in self.flags and self.flags[adj][0] <= day and self.flags[adj][1] <= known

    def summary(self, day, known):
        # Encode the severity of each advisory in seven bit planes. Each
        # intersection then sums one binary digit across all matching pairs.
        severity = [0] * 7
        flagged = 0
        spans = defaultdict(int)
        for adj, bit in self.bits.items():
            revision = self.revision(adj, (day, float("inf")))
            if not revision or revision["withdrawn_day"] is not None:
                continue
            value = revision["severity"]
            spans[fix_by(0, value)] |= bit
            if self.exploited(adj, day, known):
                flagged |= bit
            for i in range(7):
                if value & (1 << i):
                    severity[i] |= bit

        def weight(mask):
            return sum((plane & mask).bit_count() << i for i, plane in enumerate(severity))

        opened = exploited = overdue = risk = 0
        due_masks = {}
        for name in self.records:
            record, active = self.at(name, day, known)
            if not active.bits:
                continue
            accepted = 0
            for adj in self.acceptances.get(name, ()):
                if self.accepted(name, adj, day) is not None:
                    accepted |= self.bits[adj]
            opened += active.bits.bit_count()
            counted = late = 0
            for start, mask in active.groups.items():
                if start not in due_masks:
                    due_masks[start] = sum(bits for span, bits in spans.items() if day > start + span)
                counted |= mask
                late |= mask & due_masks[start]
            exploited += (counted & flagged).bit_count()
            counted &= ~accepted
            late &= ~accepted
            overdue += late.bit_count()
            total = weight(counted) + 9 * weight(counted & flagged)
            if late:
                total += 4 * (weight(late) + 9 * weight(late & flagged))
            risk += total * record["criticality"]
        return dict(day=day, open_exposures=opened, overdue=overdue,
                    exploited_open=exploited, risk=risk)
