"""Package release index and the advisory sets at each release."""
from bisect import bisect_left
from collections import defaultdict

from versions import version


def intervals(ranges, keys, eco):
    """Merge an advisory's ranges into disjoint half-open release indices."""
    spans = []
    for r in ranges:
        start, end = r["introduced"], r["fixed"]
        left = bisect_left(keys, version(eco, start)) if start else 0
        right = bisect_left(keys, version(eco, end)) if end else len(keys)
        if left < right:
            spans.append((left, right))
    merged = []
    for left, right in sorted(spans):
        if merged and left <= merged[-1][1]:
            merged[-1] = merged[-1][0], max(right, merged[-1][1])
        else:
            merged.append((left, right))
    return merged


class Package:
    def __init__(self, eco):
        self.eco = eco
        self.releases = {}
        self.needs = {}
        self.requiring = defaultdict(set)
        self.yanked = set()
        self.ranges = {}
        self._coverage = None

    def released(self, v):
        return self.releases.get(version(self.eco, v))

    def publish(self, v, requires):
        deps = {}
        for row in requires:
            lo, hi = row["range"]["introduced"], row["range"]["fixed"]
            deps[self.eco, row["package"]] = (lo and version(self.eco, lo),
                                               hi and version(self.eco, hi))
        self.needs[v] = deps
        for dep in deps:
            self.requiring[dep].add(v)
        self.releases[version(self.eco, v)] = v
        self._coverage = None

    def advise(self, aid, ranges):
        self.ranges[aid] = ranges
        self._coverage = None

    @property
    def coverage(self):
        if self._coverage is None:
            self._index()
        return self._coverage

    @property
    def spans(self):
        if self._coverage is None:
            self._index()
        return self._spans

    def _index(self):
        eco = self.eco
        keys = sorted(self.releases)
        ordered = [self.releases[k] for k in keys]
        changes = defaultdict(set)
        self._spans = {}
        for aid, ranges in self.ranges.items():
            self._spans[aid] = intervals(ranges, keys, eco)
            for left, right in self._spans[aid]:
                changes[left].add(aid)
                changes[right].add(aid)
        affected = frozenset()
        coverage = {}
        for i, v in enumerate(ordered):
            if i in changes:
                affected = affected ^ changes[i]
            coverage[v] = affected
        self._coverage = coverage
