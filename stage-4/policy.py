"""Rank Stage 4 patch plans from known fleet state and acceptance intervals."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from fractions import Fraction
from heapq import merge
from itertools import accumulate

from planner import Plan, SearchBudget, indices, package_of
from versions import version_key


REFERENCE_BY_DEFAULT = False
MAX_SCORE_CELLS = 120_000
MAX_SPECULATIVE_STATES = 512


class _Releases:
    def __init__(self, ecosystem, versions):
        self.ecosystem = ecosystem
        self.versions = versions
        self.keys = [version_key(ecosystem, version) for version in versions]
        self.all = (1 << len(self.keys)) - 1
        self.coverage = {}

    def newer(self, running):
        first = bisect_right(self.keys, running)
        return self.all ^ ((1 << first) - 1)

    def bounds(self, lower, upper):
        start = 0 if lower is None else bisect_left(self.keys, lower)
        stop = len(self.keys) if upper is None else bisect_left(self.keys, upper)
        return start, stop

    def range_mask(self, lower, upper):
        start, stop = self.bounds(lower, upper)
        return ((1 << stop) - 1) ^ ((1 << start) - 1)

    def affected(self, advisory):
        advisory_id = advisory['advisory_id']
        if advisory_id not in self.coverage:
            bounds = []
            for interval in advisory['ranges']:
                introduced, fixed = interval['introduced'], interval['fixed']
                start, stop = self.bounds(
                    None if introduced is None else version_key(self.ecosystem, introduced),
                    None if fixed is None else version_key(self.ecosystem, fixed),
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


def _closing(plan, exposure):
    targets = plan.releases.get(package_of(exposure))
    return targets.all & ~targets.affected(exposure)[0] if targets else 0


def _walk_reference(plan, ranked):
    """Repeat the singleton walk before trying the first minimal coordinated set."""
    by_deployment = defaultdict(list)
    if plan.requirements:
        for index, exposure in enumerate(ranked):
            by_deployment[exposure['deployment_id']].append((index, exposure))
    walk = enumerate(ranked)
    while plan.remaining or plan.paid:
        changed = set()
        for _, exposure in walk:
            package = package_of(exposure)
            if not plan.remaining and package not in plan.paid:
                if not plan.paid:
                    return
                continue
            deployment = plan.deployment(exposure['deployment_id'])
            if package in deployment.moved:
                continue
            candidates = plan.affordable(package, _closing(plan, exposure))
            if not candidates:
                continue
            singles = candidates & deployment.singleton(package)
            if singles:
                plan.add(deployment, {package: next(indices(singles))})
                changed.add(deployment.deployment_id)
        if not plan.requirements:
            return
        if changed:
            # An untouched deployment has the same singleton legality. Its cost was
            # already affordable if any slot remained, and a full plan buys no new group.
            walk = merge(*(by_deployment[deployment] for deployment in changed))
            continue

        for exposure in ranked:
            package = package_of(exposure)
            if not plan.remaining and package not in plan.paid:
                continue
            deployment = plan.deployment(exposure['deployment_id'])
            if package in deployment.moved:
                continue
            candidates = plan.affordable(package, _closing(plan, exposure))
            if not candidates:
                continue
            coordinated = deployment.coordinated(package, candidates)
            if coordinated:
                plan.add(deployment, coordinated)
                walk = iter(by_deployment[deployment.deployment_id])
                break
        else:
            return


def _add_risk(differences, intervals, risk):
    for start, stop in intervals:
        differences[start] += risk
        differences[stop] -= risk


class _ProjectedRisk:
    def __init__(self, day, plan, by_pair, advisories):
        self.day = day
        self.plan = plan
        self.by_pair = by_pair
        self.advisories = advisories
        self.base = {}
        self.settings = {}
        self.projections = {}
        for (deployment, _), rows in by_pair.items():
            if deployment not in self.settings:
                self.settings[deployment] = rows[0]['criticality'], min(
                    (weekday - day) % 7 or 7 for weekday in rows[0]['windows']
                )

    def _base(self, package):
        if package not in self.base:
            targets = self.plan.releases[package]
            differences = [0] * (len(targets.keys) + 1)
            weights = {}
            for advisory in self.advisories.get(package, ()):
                withdrawn = advisory.get('withdrawn_day')
                if withdrawn is not None and withdrawn <= self.day:
                    continue
                flagged = advisory['exploited_day']
                weight = advisory['severity'] * (10 if flagged is not None and flagged <= self.day else 1)
                weights[advisory['advisory_id']] = weight
                _add_risk(differences, targets.affected(advisory)[1], weight)
            self.base[package] = differences, weights
        return self.base[package]

    def _projection(self, deployment, package):
        pair = deployment, package
        if pair not in self.projections:
            targets = self.plan.releases[package]
            criticality, span = self.settings[deployment]
            differences, weights = self._base(package)
            projected = [base * span for base in differences]
            current = 0
            for exposure in self.by_pair.get(pair, ()):
                weight = weights[exposure['advisory_id']]
                until = exposure['accepted_until']
                waived = 0 if until is None else min(span, max(0, until - self.day + 1))
                first_overdue = max(self.day + waived, exposure['fix_by'] + 1)
                late_days = max(0, self.day + span - first_overdue)
                adjustment = (4 * late_days - waived) * weight
                current += span * weight + adjustment
                _add_risk(projected, targets.affected(exposure)[1], adjustment)
            self.projections[pair] = criticality, current, tuple(accumulate(projected))
        return self.projections[pair]

    def gain(self, deployment, package, index):
        if not self.advisories.get(package):
            return 0
        criticality, before, after = self._projection(deployment, package)
        return criticality * (before - after[index])


def _risk_offers(plan, ranked, open_exposures, day, advisories):
    by_pair = {}
    score_cells = 0
    for exposure in ranked:
        package = package_of(exposure)
        if package in plan.releases:
            pair = exposure['deployment_id'], package
            if pair not in by_pair:
                score_cells += len(plan.releases[package].keys)
                if score_cells > MAX_SCORE_CELLS:
                    return {}
                by_pair[pair] = []
            by_pair[pair].append(exposure)

    # A supporting upgrade can change the risk of an accepted exposure after its
    # expiry. Keep those exposures in the cost model, outside the closing targets.
    projected_rows = defaultdict(list)
    considered = {deployment for deployment, _ in by_pair}
    for exposure in open_exposures:
        package = package_of(exposure)
        deployment = exposure['deployment_id']
        if deployment in considered and package in plan.releases:
            projected_rows[deployment, package].append(exposure)
    risk = _ProjectedRisk(day, plan, projected_rows, advisories)
    offers = defaultdict(list)
    bundle_budget = SearchBudget(MAX_SPECULATIVE_STATES)
    for (deployment_id, package), exposures in by_pair.items():
        deployment = plan.deployment(deployment_id)
        closing = 0
        for exposure in exposures:
            closing |= _closing(plan, exposure)
        closing &= deployment.newer(package)
        if not closing:
            continue
        plain = package[0] == 'plain'
        singles = closing & deployment.singleton(package)
        if singles:
            options = ((risk.gain(deployment_id, package, index), index) for index in indices(singles))
            if plain:
                options = (max(options),)
            for gain, index in options:
                if gain > 0:
                    signature = ((package, index),), deployment_id if plain else ''
                    offers[signature].append((deployment_id, gain))
        elif bundle_budget.remaining:
            bundle = deployment.coordinated(package, closing, budget=bundle_budget)
            if bundle:
                gain = sum(risk.gain(deployment_id, needed, index) for needed, index in bundle.items())
                if gain > 0:
                    signature = tuple(sorted(bundle.items())), deployment_id if plain else ''
                    offers[signature].append((deployment_id, gain))
    return offers


def _offer_rank(item):
    (moves, owner), deployments = item
    return -Fraction(sum(gain for _, gain in deployments), len(moves)), len(moves), moves, owner


def _risk_plan(plan, ranked, open_exposures, day, advisories):
    # A batch has the same target versions on every member, so non-plain deployments
    # in a batch share the cost. Each member still needs its own dependency check.
    offers = _risk_offers(plan, ranked, open_exposures, day, advisories)
    for (signature, _), members in sorted(offers.items(), key=_offer_rank):
        moves = dict(signature)
        if plan.cost(moves) <= plan.remaining:
            for deployment_id, _ in sorted(members):
                deployment = plan.deployment(deployment_id)
                if deployment.can_add(moves):
                    plan.add(deployment, moves)
    if plan.remaining:
        _walk_reference(plan, ranked)


def select_upgrades(day, slots, candidates, *, reference=REFERENCE_BY_DEFAULT):
    """Return ordered upgrade records from the information available on the plan day."""
    if not slots:
        return []
    open_exposures = candidates['exposures']
    if not reference:
        open_exposures = list(open_exposures)
    ranked = sorted((row for row in open_exposures if row['accepted_until'] is None),
                    key=lambda row: (-row['weight'], row['deployment_id'], row['advisory_id']))
    if not ranked:
        return []
    releases = {package: _Releases(package[0], versions)
                for package, versions in candidates['releases'].items()}
    plan = Plan(slots, releases, candidates['requirements'], candidates['installations'])
    if reference:
        _walk_reference(plan, ranked)
    else:
        _risk_plan(plan, ranked, open_exposures, day, candidates['advisories'])
    return plan.upgrades
