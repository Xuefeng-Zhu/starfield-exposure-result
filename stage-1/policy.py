"""Stage 1 patch planning from the service's current records."""

from bisect import bisect_left, bisect_right
from functools import cache
from itertools import accumulate


REFERENCE_BY_DEFAULT = False


def _version(value):
    return tuple(map(int, value.split('.')))


class _Releases:
    def __init__(self, versions):
        self.versions = versions
        self.keys = [_version(version) for version in versions]
        self.coverage = {}

    def newer(self, running):
        first = bisect_right(self.keys, _version(running))
        return ((1 << len(self.keys)) - 1) ^ ((1 << first) - 1)

    def affected(self, advisory):
        advisory_id = advisory['advisory_id']
        if advisory_id not in self.coverage:
            bounds = []
            for interval in advisory['ranges']:
                introduced, fixed = interval['introduced'], interval['fixed']
                start = 0 if introduced is None else bisect_left(self.keys, _version(introduced))
                stop = len(self.keys) if fixed is None else bisect_left(self.keys, _version(fixed))
                if start < stop:
                    bounds.append((start, stop))

            merged = []
            for start, stop in sorted(bounds):
                if merged and start <= merged[-1][1]:
                    merged[-1] = merged[-1][0], max(merged[-1][1], stop)
                else:
                    merged.append((start, stop))
            mask = 0
            for start, stop in merged:
                mask |= ((1 << stop) - 1) ^ ((1 << start) - 1)
            self.coverage[advisory_id] = mask, merged
        return self.coverage[advisory_id]


def _upgrade(deployment_id, package, version):
    return {'deployment_id': deployment_id, 'package': package, 'version': version}


def _reference(slots, exposures, releases):
    """Implement §14, using each exposure's oldest fixing version."""
    ranking = sorted(exposures, key=lambda row: (
        -row['weight'], row['deployment_id'], row['advisory_id'],
    ))
    plan, selected = [], set()
    for exposure in ranking:
        deployment_id, package = exposure['deployment_id'], exposure['package']
        pair = deployment_id, package
        if pair in selected or package not in releases:
            continue
        targets = releases[package]
        affected, _ = targets.affected(exposure)
        fixes = targets.newer(exposure['version']) & ~affected
        if fixes:
            earliest = (fixes & -fixes).bit_length() - 1
            plan.append(_upgrade(deployment_id, package, targets.versions[earliest]))
            selected.add(pair)
            if len(plan) == slots:
                break
    return plan


def _add_risk(differences, intervals, risk):
    for start, stop in intervals:
        differences[start] += risk
        differences[stop] -= risk


def _window_risk(day, slots, exposures, releases, advisories):
    """Rank legal upgrades by avoided risk until the next maintenance day."""
    groups = {}
    for exposure in exposures:
        pair = exposure['deployment_id'], exposure['package']
        groups.setdefault(pair, []).append(exposure)

    @cache
    def base_risk(package):
        # Each known advisory also contributes if the target opens a new exposure.
        targets = releases[package]
        differences = [0] * (len(targets.keys) + 1)
        weights = {}
        for advisory in advisories.get(package, ()):
            flagged = advisory['exploited_day']
            weight = advisory['severity'] * (10 if flagged is not None and flagged <= day else 1)
            weights[advisory['advisory_id']] = weight
            _, intervals = targets.affected(advisory)
            _add_risk(differences, intervals, weight)
        return differences, weights

    choices = []
    for (deployment_id, package), opened in groups.items():
        if package not in releases:
            continue
        targets = releases[package]
        current = opened[0]
        available = targets.newer(current['version'])
        if not available:
            continue
        span = min((weekday - day) % 7 or 7 for weekday in current['windows'])
        differences, weights = base_risk(package)
        projected = [risk * span for risk in differences]
        current_risk = 0
        closing = 0
        for exposure in opened:
            affected, intervals = targets.affected(exposure)
            closing |= ~affected
            weight = weights[exposure['advisory_id']]
            late_days = min(span, max(0, day + span - 1 - exposure['fix_by']))
            overdue_extra = 4 * late_days * weight
            current_risk += weight * span + overdue_extra
            _add_risk(projected, intervals, overdue_extra)

        legal_targets = available & closing
        if not legal_targets:
            continue
        risks = accumulate(projected)
        # A later version wins on equal projected risk. Every admissible target closes
        # an open exposure, including when all available targets raise net risk.
        risk, negative_index = min(
            (risk, -index) for index, risk in enumerate(risks) if legal_targets & (1 << index)
        )
        avoided = current['criticality'] * (current_risk - risk)
        choices.append((-avoided, deployment_id, package, targets.versions[-negative_index]))

    choices.sort()
    return [_upgrade(deployment_id, package, target)
            for _, deployment_id, package, target in choices[:slots]]


def select_upgrades(day, slots, candidates, *, reference=REFERENCE_BY_DEFAULT):
    """Return ordered upgrade records for the eligible exposures and published feed."""
    if not slots:
        return []
    releases = {package: _Releases(versions) for package, versions in candidates['releases'].items()}
    exposures = candidates['exposures']
    if reference:
        return _reference(slots, exposures, releases)
    return _window_risk(day, slots, exposures, releases, candidates['advisories'])
