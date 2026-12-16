"""Plan accounting and dependency checks for simultaneous deployment upgrades."""

from collections import defaultdict

from versions import version_key


def indices(mask):
    while mask:
        low = mask & -mask
        yield low.bit_length() - 1
        mask ^= low


def package_of(row):
    return row['ecosystem'], row['package']


def _within(version, lower, upper):
    return version is not None and (lower is None or lower <= version) and (
        upper is None or version < upper)


class _SearchLimit(Exception):
    pass


class SearchBudget:
    """Bound optional candidate evaluation without limiting the reference search."""

    def __init__(self, states):
        self.remaining = states

    def spend(self):
        if not self.remaining:
            raise _SearchLimit
        self.remaining -= 1


class Deployment:
    def __init__(self, plan, deployment_id, inventory):
        self.plan = plan
        self.deployment_id = deployment_id
        self.current = {package: version_key(package[0], version)
                        for package, version in inventory.items()}
        self.moved = set()
        self.singleton_cache = {}
        self.incoming = None

    def newer(self, package):
        if package in self.moved or package not in self.current:
            return 0
        targets = self.plan.releases.get(package)
        return targets.newer(self.current[package]) if targets else 0

    def singleton(self, package):
        if package in self.moved:
            return 0
        if package not in self.singleton_cache:
            self.singleton_cache[package] = self._singleton(package)
        return self.singleton_cache[package]

    def _singleton(self, package):
        candidates = self.newer(package)
        if not candidates:
            return 0
        targets = self.plan.releases[package]
        if self.incoming is None:
            self.incoming = defaultdict(list)
            for source, version in self.current.items():
                for dependency, lower, upper in self.plan.wants(source, version):
                    self.incoming[dependency].append((lower, upper))
        for lower, upper in self.incoming.get(package, ()):
            candidates &= targets.range_mask(lower, upper)
        if package not in self.plan.requirements:
            return candidates
        for index in indices(candidates):
            if any(not _within(self.current.get(dependency), lower, upper)
                   for dependency, lower, upper in self.plan.wants(package, targets.keys[index])):
                candidates ^= 1 << index
        return candidates

    def violations(self, moves):
        """Report only broken constraints whose source or target the moves change."""
        destination = {package: self.plan.releases[package].keys[index]
                       for package, index in moves.items()}
        for source, deployed in self.current.items():
            version = destination.get(source, deployed)
            for dependency, lower, upper in self.plan.wants(source, version):
                if source in moves or dependency in moves:
                    value = destination.get(dependency, self.current.get(dependency))
                    if not _within(value, lower, upper):
                        yield source, dependency, lower, upper

    def can_add(self, moves):
        return (not self.moved.intersection(moves) and self.plan.cost(moves) <= self.plan.remaining
                and next(self.violations(moves), None) is None)

    def coordinated(self, package, root_targets, *, budget=None):
        """Find a closing set with the fewest newly upgraded packages."""
        root_targets &= self.plan.affordable(package, self.newer(package))
        singles = root_targets & self.singleton(package)
        if singles:
            return {package: next(indices(singles))}
        if not root_targets:
            return None
        signature = (package, root_targets, min(self.plan.remaining, len(self.current) - len(self.moved)),
                     tuple(sorted(self.current.items())), frozenset(self.moved),
                     tuple((p, self.plan.paid[p]) for p in sorted(self.current) if p in self.plan.paid))
        cache = self.plan.bundle_cache
        if signature in cache:
            return cache[signature]
        domains = {p: self.plan.affordable(p, self.newer(p)) for p in self.current}
        best = None
        chosen = {}
        visited = set()

        def search(spent):
            nonlocal best
            if spent > self.plan.remaining or (best is not None and len(chosen) >= len(best)):
                return
            tried = frozenset(chosen.items())
            if tried in visited:
                return
            if budget is not None:
                budget.spend()
            visited.add(tried)

            repairs = None
            for source, target, lower, upper in self.violations(chosen):
                # A valid extension either changes the requiring release or
                # leaves it in place and brings its dependency into range.
                source_mask = 0 if source in chosen else domains.get(source, 0)
                target_mask = 0 if target in chosen else domains.get(target, 0)
                if target_mask:
                    target_mask &= self.plan.releases[target].range_mask(lower, upper)
                if spent == self.plan.remaining:
                    source_mask &= self.plan.paid.get(source, 0)
                    target_mask &= self.plan.paid.get(target, 0)
                count = source_mask.bit_count() + target_mask.bit_count()
                if not count:
                    return
                if repairs is None or count < repairs[0]:
                    repairs = count, (target, target_mask), (source, source_mask)
            if repairs is None:
                best = dict(chosen)
                return
            if best is not None and len(chosen) + 1 >= len(best):
                return

            for candidate, options in repairs[1:]:
                for index in self.plan.distinct(candidate, options):
                    chosen[candidate] = index
                    search(spent + self.plan.slot_cost(candidate, index))
                    del chosen[candidate]
                    if best is not None and len(best) == 2:
                        return

        try:
            for index in self.plan.distinct(package, root_targets):
                chosen[package] = index
                search(self.plan.slot_cost(package, index))
                if best is not None and len(best) == 2:
                    break
        except _SearchLimit:
            return best
        if len(cache) >= 2048:
            cache.clear()
        cache[signature] = best
        return best


class Plan:
    def __init__(self, slots, releases, requirements, installations):
        self.remaining = slots
        self.releases = releases
        self.installations = installations
        self.requirements = {}
        self.incoming_ranges = defaultdict(set)
        self.release_forms = {}
        for package, published in requirements.items():
            ecosystem = package[0]
            versions = {}
            for version, required in published.items():
                if required:
                    versions[version] = tuple((
                        (ecosystem, entry['package']),
                        self._bound(ecosystem, entry['range']['introduced']),
                        self._bound(ecosystem, entry['range']['fixed']),
                    ) for entry in required)
                    for dependency, lower, upper in versions[version]:
                        self.incoming_ranges[dependency].add((lower, upper))
            if versions:
                self.requirements[package] = versions
        self.paid = {}
        self.upgrades = []
        self.deployments = {}
        self.bundle_cache = {}

    @staticmethod
    def _bound(ecosystem, text):
        return None if text is None else version_key(ecosystem, text)

    def wants(self, package, version):
        return self.requirements.get(package, {}).get(version, ())

    def distinct(self, package, options):
        """Keep one target for each identical constraint effect and marginal cost."""
        if options.bit_count() < 2:
            yield from indices(options)
            return
        if package not in self.release_forms:
            targets = self.releases[package]
            events = [0] * (len(targets.keys) + 1)
            for offset, (lower, upper) in enumerate(self.incoming_ranges.get(package, ())):
                start, stop = targets.bounds(lower, upper)
                events[start] ^= 1 << offset
                events[stop] ^= 1 << offset
            enables = 0
            forms = []
            for index, version in enumerate(targets.keys):
                enables ^= events[index]
                forms.append((enables, frozenset(self.wants(package, version))))
            self.release_forms[package] = forms
        forms = self.release_forms[package]
        seen = set()
        for index in indices(options):
            signature = forms[index], self.slot_cost(package, index)
            if signature not in seen:
                seen.add(signature)
                yield index

    def deployment(self, deployment_id):
        if deployment_id not in self.deployments:
            self.deployments[deployment_id] = Deployment(
                self, deployment_id, self.installations[deployment_id],
            )
        return self.deployments[deployment_id]

    def affordable(self, package, targets):
        return targets if self.remaining else targets & self.paid.get(package, 0)

    def slot_cost(self, package, index):
        return int(not self.paid.get(package, 0) & (1 << index))

    def cost(self, moves):
        return sum(self.slot_cost(package, index) for package, index in moves.items())

    def add(self, deployment, moves):
        for package, index in moves.items():
            ecosystem, name = package
            self.remaining -= self.slot_cost(package, index)
            if ecosystem != 'plain':
                self.paid[package] = self.paid.get(package, 0) | (1 << index)
            targets = self.releases[package]
            deployment.current[package] = targets.keys[index]
            deployment.moved.add(package)
            self.upgrades.append({'deployment_id': deployment.deployment_id, 'ecosystem': ecosystem,
                                  'package': name, 'version': targets.versions[index]})
        deployment.singleton_cache.clear()
        deployment.incoming = None
