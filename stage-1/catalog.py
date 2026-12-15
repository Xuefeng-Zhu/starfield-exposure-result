"""Package release index and the advisory sets at each release."""
from bisect import bisect_left
from collections import Counter, defaultdict

from contract import version


class Package:
    def __init__(self):
        self.releases = set()
        self.ranges = {}
        self._coverage = None

    def publish(self, v):
        self.releases.add(v)
        self._coverage = None

    def advise(self, aid, ranges):
        self.ranges[aid] = ranges
        self._coverage = None

    @property
    def coverage(self):
        if self._coverage is None:
            self._index()
        return self._coverage

    def _index(self):
        # Sweep the sorted endpoints. Counts preserve the union even if
        # multiple ranges on the same advisory overlap.
        ordered = sorted(self.releases, key=version)
        keys = list(map(version, ordered))
        events = defaultdict(Counter)
        for aid, ranges in self.ranges.items():
            for r in ranges:
                start, end = r["introduced"], r["fixed"]
                left = bisect_left(keys, version(start)) if start else 0
                right = bisect_left(keys, version(end)) if end else len(keys)
                if left < right:
                    events[left][aid] += 1
                    events[right][aid] -= 1
        active = Counter()
        affected = frozenset()
        coverage = {}
        for i, v in enumerate(ordered):
            if i in events:
                active += events[i]
                affected = frozenset(active)
            coverage[v] = affected
        self._coverage = coverage
