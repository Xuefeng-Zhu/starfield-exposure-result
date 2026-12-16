from bisect import bisect_right
from collections import defaultdict
from heapq import merge

from temporal import open_episode
from validation import package_key
from versions import version_key


class ExploitCorrection:
    """Additional exploited counts and risk for one retrospectively flagged advisory."""

    def __init__(self, received, since, changes):
        self.received = received
        self.since = since
        self.days = sorted(changes)
        totals = [(0, 0)]
        for day in self.days:
            counts, risk = totals[-1]
            delta_counts, delta_risk = changes[day]
            totals.append((counts + delta_counts, risk + delta_risk))
        self.totals = totals

    def at(self, day):
        return self.totals[bisect_right(self.days, day)]


def revised_openings(scans, revisions, package, received, cutoff, openings):
    version = opened = coverage = None
    scan_start = revision_start = 0
    if cutoff is not None:
        scan_start = scans.at_index(cutoff, received) + 1
        revision_start = revisions.at_index(cutoff, received) + 1
        if scan_start:
            version = scans.records[scan_start - 1].value.get(package)
        if revision_start:
            coverage = revisions.records[revision_start - 1].value
        if openings:
            opened = openings[next(reversed(openings))]
    scan_events = ((entry.moment, 0, entry.value) for entry in scans.records[scan_start:] if entry.received_day <= received)
    revision_events = ((entry.moment, 1, entry.value) for entry in revisions.records[revision_start:])
    for moment, kind, value in merge(scan_events, revision_events, key=lambda event: event[0]):
        if kind == 0:
            observed = value.get(package)
            if observed == version:
                continue
            version = observed
        else:
            coverage = value
        holds = coverage is not None and version is not None and coverage.affects(version_key(package[0], version))
        if holds and opened is None:
            opened = moment[0]
            openings[moment[0]] = opened
        elif not holds and opened is not None:
            opened = None
            openings[moment[0]] = None
    return openings


def opening_days(fleet, deployment_id, advisory_id, advisory, package, received):
    timeline = fleet.history.exposures[deployment_id].get(advisory_id, ())
    days = fleet.history.days
    first_late = fleet.first_late.get(deployment_id, {}).get(package)
    if first_late is None:
        return {days[code]: (days[code] if index % 2 == 0 else None) for index, code in enumerate(timeline)}
    cutoff = first_late - 1 if first_late > fleet.history_floor else None
    prefix = {}
    if cutoff is not None:
        for index, code in enumerate(timeline):
            day = days[code]
            if day > cutoff:
                break
            prefix[day] = day if index % 2 == 0 else None
    return revised_openings(fleet.scans[deployment_id], advisory.revisions, package, received, cutoff, prefix)


def interval_change(changes, start, end, exposures, risk):
    if start >= end:
        return
    changes[start][0] += exposures
    changes[start][1] += risk
    changes[end][0] -= exposures
    changes[end][1] -= risk


def exploit_risk(changes, left, right, opened, revision, criticality):
    base = criticality * revision.record["severity"] * 9
    first_overdue = opened + revision.delay + 1
    interval_change(changes, left, min(right, first_overdue), 0, base)
    interval_change(changes, max(left, first_overdue), right, 0, 5 * base)


def compile_exploit(fleet, advisory_id, since):
    received = fleet.day
    start = max(since, fleet.history_floor)
    advisory = fleet.advisories[advisory_id]
    package = package_key(advisory.record)
    changes = defaultdict(lambda: [0, 0])
    severity_days = {moment[0] for moment in advisory.revisions.moments if start < moment[0] < received}
    initial_revision = advisory.at(start, received)
    for deployment_id in fleet.deployments:
        settings = fleet.history.settings[deployment_id]
        accepted = fleet.acceptances.get((deployment_id, advisory_id), ())
        timeline = fleet.history.exposures[deployment_id].get(advisory_id, ())
        if not severity_days and not accepted and len(settings.days) == 1 and len(timeline) == 1 and (
            package not in fleet.first_late.get(deployment_id, {})
        ):
            opened = fleet.history.days[timeline[0]]
            left = max(start, opened)
            if left < received:
                criticality, _windows = settings.at(left)
                interval_change(changes, left, received, 1, 0)
                exploit_risk(changes, left, received, opened, initial_revision, criticality)
            continue
        openings = opening_days(fleet, deployment_id, advisory_id, advisory, package, received)
        if not openings:
            continue
        acceptance_edges = {day for lower, upper in accepted for day in (lower, upper + 1)}
        changes_in_time = {*openings, *settings.days, *severity_days, *acceptance_edges}
        points = [start, *sorted(day for day in changes_in_time if start < day < received), received]
        episode_days = sorted(openings)
        for left, right in zip(points, points[1:]):
            index = bisect_right(episode_days, left) - 1
            opened = openings[episode_days[index]] if index >= 0 else None
            if opened is None:
                continue
            interval_change(changes, left, right, 1, 0)
            if any(lower <= left <= upper for lower, upper in accepted):
                continue
            revision = advisory.at(left, received)
            criticality, _windows = settings.at(left)
            exploit_risk(changes, left, right, opened, revision, criticality)
    return ExploitCorrection(received, start, changes)


def next_opening(opened, version, coverage, ecosystem, day):
    holds = coverage is not None and version is not None and coverage.affects(version_key(ecosystem, version))
    if not holds:
        return None
    return day if opened is None else opened


def same_version(ecosystem, left, right):
    if left is None or right is None:
        return left is right
    return version_key(ecosystem, left) == version_key(ecosystem, right)


def risk_difference(before, after, coverage, criticality, exploited, accepted, day):
    count = int(after is not None) - int(before is not None)
    if accepted is not None:
        return count, 0, count if exploited else 0, 0
    was_late = before is not None and day > before + coverage.delay
    is_late = after is not None and day > after + coverage.delay
    overdue = int(is_late) - int(was_late)
    base = criticality * coverage.record["severity"] * (10 if exploited else 1)
    return count, overdue, count if exploited else 0, base * (count + 4 * overdue)


def late_scan_effect(fleet, deployment, package, day, prior_version, new_version, *, prior_late):
    """Measure one scan's marginal effect on earlier days and the live openings."""
    ecosystem = package[0]
    scans = fleet.scans[deployment]
    received = fleet.day
    settings = fleet.history.settings[deployment] if fleet.history is not None else None
    start = bisect_right(scans.moments, (day, float("inf")))
    later_scans = [
        (entry.moment, 0, entry.value.get(package)) for entry in scans.records[start:]
    ]
    results = {}
    deltas = fleet.late_effects.setdefault(received, {}) if settings is not None else {}
    first_day = max(day, fleet.history_floor)
    criticalities = {d: settings.at(d)[0] for d in range(first_day, received)} if settings is not None else {}
    needs_replay = settings is None or day < fleet.history_floor or (prior_late is not None and prior_late <= day)
    code = None if needs_replay else fleet.history.day_code(day)
    cutoff = None if prior_late is None else prior_late - 1
    cutoff_code = None
    if settings is not None and cutoff is not None and fleet.history_floor <= cutoff < day:
        cutoff_code = fleet.history.day_code(cutoff)
    for advisory_id, advisory in fleet.by_package.get(package, {}).items():
        revisions = advisory.revisions
        start = bisect_right(revisions.moments, (day, float("inf")))
        later = ((entry.moment, 1, entry.value) for entry in revisions.records[start:])
        events = iter(merge(later_scans, later, key=lambda event: event[0]))
        event = next(events, None)
        coverage = advisory.at(day, received)
        before_version, after_version = prior_version, new_version
        if needs_replay:
            baseline = None
            if cutoff_code is not None:
                timeline = fleet.history.exposures[deployment].get(advisory_id)
                baseline = (cutoff, fleet.history.opened_at(timeline, cutoff_code) if timeline else None)
            before = open_episode(scans, advisory, package, day, received, fleet.sequence - 1, baseline=baseline)
        else:
            timeline = fleet.history.exposures[deployment].get(advisory_id)
            before = None if timeline is None else fleet.history.opened_at(timeline, code)
        after = next_opening(before, after_version, coverage, ecosystem, day)
        for date in range(day, received + 1):
            while event is not None and event[0][0] <= date:
                moment, kind, value = event
                if kind == 0:
                    before_version = after_version = value
                else:
                    coverage = value
                before = next_opening(before, before_version, coverage, ecosystem, moment[0])
                after = next_opening(after, after_version, coverage, ecosystem, moment[0])
                event = next(events, None)
            if before == after and before_version == after_version:
                live = fleet.exposures[deployment].get(advisory_id)
                after = None if live is None else live[0]
                break
            if before == after or date not in criticalities:
                continue
            delta = risk_difference(
                before, after, coverage, criticalities[date], advisory.exploited(date, received),
                fleet.accepted_until(deployment, advisory_id, date), date,
            )
            if any(delta):
                totals = deltas.setdefault(date, [0, 0, 0, 0])
                for index, change in enumerate(delta):
                    totals[index] += change
        results[advisory_id] = after
    return results
