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
    groups: tuple

    def opened(self, ids):
        # Equal opening and deadline dates share one immutable bit mask.
        held = {}
        for episode, mask in self.groups:
            while mask:
                bit = mask & -mask
                held[ids[bit.bit_length() - 1]] = episode
                mask -= bit
        return held


class History:
    """Effective-day records plus the prior answers changed by late scans."""
    def __init__(self):
        self.floor = self.knowledge_floor = 0
        self.starts = defaultdict(list)
        self.versions = defaultdict(list)
        self.superseded = defaultdict(list)
        self.local = defaultdict(list)
        self.updates = []
        self.revisions = defaultdict(list)
        self.flagged = {}
        self.acceptances = defaultdict(dict)

    def revise(self, moment, adv):
        self.updates.append((*moment, "revision", adv))
        self.revisions[adv["advisory_id"]].append((moment, adv))

    def revision(self, aid, moment):
        revisions = self.revisions[aid]
        i = bisect_right(revisions, (moment,))  # scans never tie a revision's sequence
        return revisions[i - 1][1] if i else None

    def accept(self, d, aid, day, until):
        intervals = self.acceptances[d].setdefault(aid, [])
        # Only extensions of the running maximum change an answer.
        if not intervals or until > intervals[-1][1]:
            intervals.append((day, until))

    def until(self, d, aid, day):
        intervals = self.acceptances.get(d, {}).get(aid)
        if intervals:
            i = bisect_right(intervals, (day + 1,))
            if i and intervals[i - 1][1] >= day:
                return intervals[i - 1][1]
        return None

    def accepted(self, d, day, bits):
        mask = 0
        for aid in self.acceptances.get(d, ()):
            if self.until(d, aid, day) is not None:
                mask |= bits[aid]
        return mask

    @staticmethod
    def snapshot(fleet, d):
        return Record(fleet.deployments[d].copy(), fleet.inventory[d], fleet.via[d],
                      tuple(fleet.risk.episodes.get(d, {}).items()))

    def repeat_scan(self, fleet, d, day, inventory):
        """Identical inventory only changes the last scan date. Neither
        exposure reads nor summaries at any knowledge cutoff can change."""
        prior = self.at(d, day)
        if inventory != (prior.inventory if prior else fleet.inventory[d]):
            return False
        i = bisect_right(self.starts[d], day)
        if day and (not i or self.starts[d][i - 1] != day):
            self.starts[d].insert(i, day)
            self.versions[d].insert(i, prior or self.snapshot(fleet, d))
            i += 1
        for j in range(i, len(self.versions[d])):
            entry = self.versions[d][j]
            last = entry.row["last_scan_day"]
            if last is not None and last >= day:
                return True
            self.versions[d][j] = entry._replace(row=dict(entry.row, last_scan_day=day))
        row = fleet.deployments[d]
        if row["last_scan_day"] is None or day > row["last_scan_day"]:
            row["last_scan_day"] = day
        return True

    def before(self, fleet, d, day):
        # Save at most one predecessor per deployment and effective day.
        if day == 0 or (self.starts[d] and self.starts[d][-1] == day):
            return
        self.starts[d].append(day)
        self.versions[d].append(self.snapshot(fleet, d))

    def at(self, d, day, known=None):
        if known is not None:
            changes = self.superseded.get((d, day), ())
            i = bisect_right(changes, (known + 1,))
            if i < len(changes):
                return changes[i][1]
        transitions = self.starts.get(d, ())
        i = bisect_right(transitions, day)
        return self.versions[d][i] if i < len(transitions) else None

    def rewind(self, fleet, d, day):
        """Return to the end of day, just before inserting the new scan.
        Save the previous knowledge once per arrival day. Only days in the
        14-day correction window can change for a past knowledge query.
        """
        current = self.snapshot(fleet, d)
        for when in range(day, fleet.day):
            changes = self.superseded[d, when]
            if not changes or changes[-1][0] != fleet.day:
                changes.append((fleet.day, self.at(d, when) or current))
        prior = self.at(d, day)
        if prior:
            i = bisect_right(self.starts[d], day)
            del self.starts[d][i:]
            del self.versions[d][i:]
            fleet.deployments[d] = prior.row.copy()
            fleet.inventory[d] = prior.inventory
            fleet.via[d] = prior.via
            fleet.open[d] = prior.opened(fleet.risk.ids)
            fleet.risk.episodes.pop(d, None)
            fleet.risk.deadlines.pop(d, None)
            for aid, episode in fleet.open[d].items():
                adv = fleet.advisories[aid]
                fleet.risk.add(d, (adv["ecosystem"], adv["package"]), aid, episode)

    def following(self, d, day):
        # Sequence numbers are unique within a journal. Both inputs are
        # ordered by effective day, then acceptance order.
        local = self.local[d]
        return sorted(local[bisect_right(local, (day + 1,)):] +
                      self.updates[bisect_right(self.updates, (day + 1,)):])
