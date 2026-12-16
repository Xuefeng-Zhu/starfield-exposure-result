from bisect import bisect_right
from dataclasses import dataclass, field

from validation import fix_delay
from versions import version_key


@dataclass(frozen=True)
class Observation:
    moment: tuple[int, int]
    received_day: int
    value: object


class Timeline:
    """Effective order with a separate cutoff on when observations were received."""

    def __init__(self):
        self.moments = []
        self.records = []

    def insert(self, moment, received_day, value):
        record = Observation(moment, received_day, value)
        if not self.moments or self.moments[-1] < moment:
            self.moments.append(moment)
            self.records.append(record)
        else:
            position = bisect_right(self.moments, moment)
            self.moments.insert(position, moment)
            self.records.insert(position, record)

    def known_index(self, position, known, through=None):
        while position >= 0 and (
            self.records[position].received_day > known
            or (through is not None and self.moments[position][1] > through)
        ):
            position -= 1
        return position

    def at_index(self, day, known, through=None):
        return self.known_index(bisect_right(self.moments, (day, float("inf"))) - 1, known, through)

    def at(self, day, known):
        index = self.at_index(day, known)
        return self.records[index] if index >= 0 else None


@dataclass
class Coverage:
    record: dict
    intervals: tuple = field(init=False)
    delay: int = field(init=False)
    matches: dict = field(default_factory=dict, init=False)

    def __post_init__(self):
        ecosystem = self.record["ecosystem"]
        self.intervals = tuple(
            (
                None if item["introduced"] is None else version_key(ecosystem, item["introduced"]),
                None if item["fixed"] is None else version_key(ecosystem, item["fixed"]),
            )
            for item in self.record["ranges"]
        )
        self.delay = fix_delay(self.record["severity"])

    def affects(self, version):
        if self.record["withdrawn_day"] is not None:
            return False
        if version not in self.matches:
            self.matches[version] = any(
                (low is None or low <= version) and (high is None or version < high)
                for low, high in self.intervals
            )
        return self.matches[version]


class Advisory:
    def __init__(self, record, moment, received_day):
        self.revisions = Timeline()
        self.flag_received = None
        self.revise(record, moment, received_day)

    def revise(self, record, moment, received_day):
        self.record = record
        self.coverage = Coverage(record)
        self.revisions.insert(moment, received_day, self.coverage)

    def flag(self, record, received_day):
        self.flag_received = received_day
        self.record = record

    def exploited(self, day, known):
        since = self.record["exploited_day"]
        return since is not None and self.flag_received <= known and since <= day

    def at(self, day, known):
        observation = self.revisions.at(day, known)
        return None if observation is None else observation.value


def open_episode(scans, advisory, package, day, known, through=None, *, baseline=None):
    """Walk predecessor moments while the exposure holds, including same-day gaps."""
    versions = advisory.revisions
    scan_index = scans.at_index(day, known, through)
    revision_index = versions.at_index(day, known, through)
    if scan_index < 0 or revision_index < 0:
        return None
    revision = versions.records[revision_index].value
    current = scans.records[scan_index].value.get(package)
    if current is None or not revision.affects(version_key(package[0], current)):
        return None

    while True:
        scan = scans.records[scan_index]
        change = versions.records[revision_index]
        if baseline is not None and max(scan.moment, change.moment)[0] <= baseline[0]:
            return baseline[1]
        if scan.moment > change.moment:
            scan_index = scans.known_index(scan_index - 1, known, through)
            if scan_index < 0:
                return scan.moment[0]
            current = scans.records[scan_index].value.get(package)
            if current is None or not change.value.affects(version_key(package[0], current)):
                return scan.moment[0]
        else:
            revision_index = versions.known_index(revision_index - 1, known, through)
            if revision_index < 0:
                return change.moment[0]
            older = versions.records[revision_index].value
            if not older.affects(version_key(package[0], current)):
                return change.moment[0]
