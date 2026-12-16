"""Stage 2 patch planning from the service's current records."""

from bisect import bisect_left, bisect_right
from heapq import heapify, heappop, heappush
from itertools import accumulate

from versions import version_key


REFERENCE_BY_DEFAULT = False
# Large option matrices leave too little of the one-second deadline for building
# the fleet snapshot and writing the plan. The reference still fills those plans.
MAX_SCORED_OPTIONS = 120_000


class _Releases:
    def __init__(self, ecosystem, versions):
        self.ecosystem = ecosystem
        self.versions = versions
        self.keys = [version_key(ecosystem, version) for version in versions]
        self.coverage = {}

    def newer(self, running):
        first = bisect_right(self.keys, version_key(self.ecosystem, running))
        return ((1 << len(self.keys)) - 1) ^ ((1 << first) - 1)

    def affected(self, advisory):
        advisory_id = advisory['advisory_id']
        if advisory_id not in self.coverage:
            bounds = []
            for interval in advisory['ranges']:
                introduced, fixed = interval['introduced'], interval['fixed']
                start = 0 if introduced is None else bisect_left(
                    self.keys, version_key(self.ecosystem, introduced),
                )
                stop = len(self.keys) if fixed is None else bisect_left(
                    self.keys, version_key(self.ecosystem, fixed),
                )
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


class _Plan:
    def __init__(self, slots, releases):
        self.slots = slots
        self.releases = releases
        self.spent = 0
        self.upgrades = []
        self.pairs = set()
        self.shared = {}

    def add(self, deployment, package, index):
        ecosystem, name = package
        if ecosystem == 'plain':
            self.spent += 1
        else:
            previous = self.shared.get(package, 0)
            current = previous | (1 << index)
            self.spent += current != previous
            self.shared[package] = current
        self.pairs.add((deployment, package))
        self.upgrades.append({'deployment_id': deployment, 'ecosystem': ecosystem,
                              'package': name, 'version': self.releases[package].versions[index]})


def _reference(plan, exposures, *, use_shared_at_capacity=True):
    """Walk §14's ordered exposures and use the oldest affordable fixing release."""
    ranking = sorted(exposures, key=lambda row: (
        -row['weight'], row['deployment_id'], row['advisory_id'],
    ))
    for exposure in ranking:
        full = plan.spent == plan.slots
        if full and not use_shared_at_capacity:
            break
        deployment = exposure['deployment_id']
        package = exposure['ecosystem'], exposure['package']
        if (deployment, package) in plan.pairs or package not in plan.releases:
            continue
        if full and package not in plan.shared:
            continue
        targets = plan.releases[package]
        affected, _ = targets.affected(exposure)
        fixes = targets.newer(exposure['version']) & ~affected
        if full:
            fixes &= plan.shared[package]
        if fixes:
            plan.add(deployment, package, (fixes & -fixes).bit_length() - 1)


def _add_risk(differences, intervals, risk):
    for start, stop in intervals:
        differences[start] += risk
        differences[stop] -= risk


def _base_risk(day, targets, advisories):
    differences = [0] * (len(targets.keys) + 1)
    starts_and_ends = [0] * (len(targets.keys) + 1)
    weights = {}
    for offset, advisory in enumerate(advisories):
        flagged = advisory['exploited_day']
        weight = advisory['severity'] * (10 if flagged is not None and flagged <= day else 1)
        weights[advisory['advisory_id']] = weight
        _, intervals = targets.affected(advisory)
        _add_risk(differences, intervals, weight)
        marker = 1 << offset
        for start, stop in intervals:
            starts_and_ends[start] ^= marker
            starts_and_ends[stop] ^= marker

    # A later release with the same set of affected advisories has the same
    # projected risk and can be reached by every deployment that can use the earlier one.
    latest = {}
    affected = 0
    for index, toggles in enumerate(starts_and_ends[:-1]):
        affected ^= toggles
        latest[affected] = index
    representatives = sum(1 << index for index in latest.values())
    return differences, weights, representatives


def _positive_gains(targets, opened, base, span, available, late_by_advisory):
    differences, weights, _ = base
    projected = [risk * span for risk in differences]
    current_risk = 0
    closing = 0
    for exposure in opened:
        affected, intervals = targets.affected(exposure)
        closing |= ~affected
        weight = weights[exposure['advisory_id']]
        overdue_extra = 4 * late_by_advisory.get(exposure['advisory_id'], 0) * weight
        current_risk += weight * span + overdue_extra
        _add_risk(projected, intervals, overdue_extra)
    legal_targets = available & closing
    for index, risk in enumerate(accumulate(projected)):
        if risk < current_risk and legal_targets & (1 << index):
            yield index, current_risk - risk


def _window_risk(day, plan, exposures, advisories):
    """Pick the slot that removes the most risk on still-unassigned deployments."""
    groups = {}
    for exposure in exposures:
        package = exposure['ecosystem'], exposure['package']
        groups.setdefault((exposure['deployment_id'], package), []).append(exposure)

    bases, cohorts = {}, {}
    for pair, opened in groups.items():
        deployment, package = pair
        if package not in plan.releases:
            continue
        targets = plan.releases[package]
        if package not in bases:
            bases[package] = _base_risk(day, targets, advisories.get(package, ()))
        current = opened[0]
        available = targets.newer(current['version']) & bases[package][2]
        if not available:
            continue
        span = min((weekday - day) % 7 or 7 for weekday in current['windows'])
        last_day = day + span - 1
        late = tuple(sorted((e['advisory_id'], min(span, last_day - e['fix_by']))
                            for e in opened if e['fix_by'] < last_day))
        # Versions with the same newer targets can still have different open advisories.
        running = version_key(package[0], current['version'])
        cohort = package, running, span, available, late
        if cohort not in cohorts:
            cohorts[cohort] = opened, []
        cohorts[cohort][1].append((deployment, current['criticality']))

    if sum(len(plan.releases[package].keys) for package, *_ in cohorts) > MAX_SCORED_OPTIONS:
        _reference(plan, exposures)
        return

    members, offers, by_member, totals = [], {}, {}, {}

    def offer(member, slot, gain):
        offers.setdefault(slot, []).append(member)
        by_member.setdefault(member, []).append((slot, gain))
        totals[slot] = totals.get(slot, 0) + gain

    for (package, _, span, available, late), (opened, deployments) in cohorts.items():
        targets = plan.releases[package]
        gains = _positive_gains(targets, opened, bases[package], span, available, dict(late))
        plain = package[0] == 'plain'
        if plain:
            best = max(gains, key=lambda item: (item[1], item[0]), default=None)
            if best is not None:
                index, gain = best
                for deployment, criticality in deployments:
                    member = len(members)
                    members.append((deployment,))
                    offer(member, (package, -index, deployment), gain * criticality)
        else:
            criticality = sum(value for _, value in deployments)
            member = len(members)
            members.append(tuple(deployment for deployment, _ in deployments))
            for index, gain in gains:
                offer(member, (package, -index, ''), gain * criticality)

    queue = [(-score, slot) for slot, score in totals.items()]
    heapify(queue)
    assigned = set()
    while queue and plan.spent < plan.slots:
        score, slot = heappop(queue)
        if score != -totals[slot]:
            continue
        package, negative_index, _ = slot
        changed = set()
        deployments = []
        for member in offers[slot]:
            if member in assigned:
                continue
            assigned.add(member)
            deployments.extend(members[member])
            for neighbor, gain in by_member[member]:
                totals[neighbor] -= gain
                changed.add(neighbor)
        for deployment in sorted(deployments):
            plan.add(deployment, package, -negative_index)
        for neighbor in changed:
            if totals[neighbor] > 0:
                heappush(queue, (-totals[neighbor], neighbor))

    # Fill remaining slots even if each legal target increases known risk.
    if plan.spent < plan.slots:
        _reference(plan, exposures, use_shared_at_capacity=False)


def select_upgrades(day, slots, candidates, *, reference=REFERENCE_BY_DEFAULT):
    """Return ordered upgrade records for the eligible exposures and published feed."""
    if not slots:
        return []
    releases = {package: _Releases(package[0], versions)
                for package, versions in candidates['releases'].items()}
    plan = _Plan(slots, releases)
    exposures = list(candidates['exposures'])
    if reference:
        _reference(plan, exposures)
    else:
        _window_risk(day, plan, exposures, candidates['advisories'])
    return plan.upgrades
