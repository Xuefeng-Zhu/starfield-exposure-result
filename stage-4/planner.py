"""Choose distinct upgrades by estimated avoidable risk before the next window."""
from heapq import nlargest
from itertools import accumulate, groupby
from operator import itemgetter

from contract import require, check_version
from versions import ECOSYSTEMS, version
from resolver import Constraints


def urgency(a, day):
    # Scale by 1000 to retain integer precision for likelihood. Unflagged
    # advisories have less remaining near-term uncertainty as they age.
    severity = a["severity"]
    if a["exploited_day"] is not None:
        return severity * 10000
    age = day - a["published_day"]
    return severity * (1000 + 3 * a["likelihood"] * 10 // (10 + age))


def excluded(package, running, cache):
    """A joint upgrade can change versions but cannot install a missing package."""
    missing = frozenset(dep for dep in package.requiring if dep not in running)
    key = package, missing
    if key not in cache:
        cache[key] = frozenset(package.yanked).union(*(package.requiring[q] for q in missing))
    return cache[key]


class Targets:
    """Score all releases with a sweep of the advisory boundaries."""
    def __init__(self, package, weights, ignored):
        self.versions = list(package.coverage)
        self.index = {v: i for i, v in enumerate(self.versions)}
        self.spans = package.spans
        self.weights = weights
        change = [0] * (len(self.versions) + 1)
        for aid, spans in self.spans.items():
            if aid in ignored:
                continue
            for left, right in spans:
                change[left] += weights[aid]
                change[right] -= weights[aid]
        self.base = list(accumulate(change))

    def evaluate(self, v, held, deadlines, day, wait, ranked, blocked):
        # Count continuing exposures separately from their risk. A zero-risk
        # advisory still needs a slot if a newer version can close it.
        n = len(self.versions)
        count = [0] * (n + 1)
        penalty = [0] * (n + 1)
        current = 0
        for aid in held:
            due = deadlines[aid][1]
            late_days = min(wait, max(0, day + wait - 1 - due))
            extra = 4 * self.weights[aid] * late_days // wait
            current += self.weights[aid] + extra
            for left, right in self.spans[aid]:
                count[left] += 1
                count[right] -= 1
                penalty[left] += extra
                penalty[right] -= extra

        best = None
        choices = []
        running = self.index[v]
        continuing = late = 0
        for i in range(n):
            continuing += count[i]
            late += penalty[i]
            if i > running and continuing < len(held) and self.versions[i] not in blocked:
                benefit = current - self.base[i] - late
                # Newest wins ties. New exposures have no overdue premium.
                if ranked:
                    choices.append((benefit, i))
                elif best is None or benefit >= best[0]:
                    best = benefit, self.versions[i]
        return sorted(choices, reverse=True) if ranked else best


def upgrades(fleet, day, slots):
    if not slots:
        return []
    weights = {a: urgency(row, day) for a, row in fleet.advisories.items()}
    options, choices = {}, {}
    exclusions = {}
    groups = {}
    candidates = []
    for did, deployment in fleet.deployments.items():
        windows = deployment["windows"]
        if not fleet.windowed(did, day):
            continue
        wait = min((w - day) % 7 or 7 for w in windows)
        accepted = fleet.timeline.accepted(did, day)
        for name, v in fleet.running[did].items():
            package = fleet.catalog[name]
            held = package.coverage[v]
            ignored = frozenset(accepted.keys() & package.ranges.keys()) if accepted else frozenset()
            if ignored:
                held = held - ignored
            if not held:
                continue
            group_key = name, ignored
            if group_key not in options:
                options[group_key] = Targets(package, weights, ignored)
            deadlines = fleet.open[did]
            blocked = excluded(package, fleet.running[did], exclusions)
            key = group_key, v, blocked, wait, tuple(deadlines[a][1] for a in held)
            if key not in choices:
                choices[key] = options[group_key].evaluate(
                    v, held, deadlines, day, wait, fleet.dependencies, blocked)
            choice = choices[key]
            if fleet.dependencies:
                if choice:
                    candidates.append((did, name, choice, deployment["criticality"] * (wait + 30)))
            elif choice is not None:
                benefit, target = choice
                # Give scarce windows a modest premium over a month of risk.
                priority = benefit * deployment["criticality"] * (wait + 30)
                slot = slot_id(did, name, target)
                if slot not in groups:
                    groups[slot] = [0, []]
                group = groups[slot]
                group[0] += priority
                group[1].append(did)

    if candidates:
        return joint(fleet, candidates, slots)

    # Each deployment/package contributes its best closure exactly once.
    # Taking a group consumes one slot, regardless of the number of members.
    chosen = nlargest(slots, groups, key=lambda s: (groups[s][0], s))
    return [dict(deployment_id=did, ecosystem=name[0], package=name[1], version=v)
            for owner, name, v in chosen for did in groups[owner, name, v][1]]


def slot_id(did, name, v):
    return (did if name[0] == "plain" else ""), name, v


def compact(upgrades):
    """Encode a consecutive run of identical targets once, preserving row order."""
    identity = itemgetter("ecosystem", "package", "version")
    return [[eco, package, v, [r["deployment_id"] for r in rows]]
            for (eco, package, v), rows in groupby(upgrades, identity)]


def restore_plan(fleet, day, slots, groups):
    """Verify recorded slots against the inventory as it stood at plan time."""
    require(type(groups) is list)
    eligible = {did for did in fleet.running if fleet.windowed(did, day)}
    used = set()
    charged = set()
    moved = {}
    rows = []
    for group in groups:
        require(type(group) is list and len(group) == 4)
        eco, package, target, members = group
        require(eco in ECOSYSTEMS and type(package) is str)
        name = eco, package
        require(name in fleet.catalog and type(members) is list and members)
        catalog = fleet.catalog[name]
        order = check_version(eco, target)
        require(catalog.releases.get(order) == target and target not in catalog.yanked)
        for did in members:
            require(type(did) is str and did in eligible and (did, name) not in used)
            current = fleet.running[did].get(name)
            require(current is not None and order > version(eco, current))
            used.add((did, name))
            if fleet.dependencies:
                moved.setdefault(did, {})[name] = target
            charged.add(slot_id(did, name, target))
            # Stored responses are immutable. Daily retries can share identical
            # upgrade records even when the team never installed the upgrade.
            row = fleet.last_targets.get((did, name))
            if row is None or row["version"] != target:
                row = dict(deployment_id=did, ecosystem=eco, package=package, version=target)
                fleet.last_targets[did, name] = row
            rows.append(row)
    require(len(charged) <= slots)
    if fleet.dependencies:
        validate_joint(fleet, moved, eligible, slots - len(charged), day)
    elif len(charged) < slots:
        check_remaining(fleet, eligible, used, day)
    return rows


def check_remaining(fleet, eligible, used, day):
    checked = set()
    for did, running in fleet.running.items():
        if did not in eligible:
            continue
        accepted = fleet.timeline.accepted(did, day)
        for name, v in running.items():
            package = fleet.catalog[name]
            held = package.coverage[v]
            if accepted:
                held = held.difference(accepted)
            if (did, name) in used or (name, v, held) in checked:
                continue
            if held:
                current = version(name[0], v)
                require(all(w in package.yanked or version(name[0], w) <= current
                            or held <= affected for w, affected in package.coverage.items()))
            checked.add((name, v, held))


class Selection:
    """Slot accounting and constraint state for one simultaneous plan."""
    def __init__(self, fleet, slots):
        self.rules = Constraints(fleet.catalog)
        self.running = fleet.running
        self.remaining = slots
        self.paid = {}
        self.fixed = {}
        self.inventories = {}
        self.instances = {}
        self.rows = []

    def inventory(self, did):
        if did not in self.inventories:
            running = self.running[did]
            signature = frozenset(running.items())
            if signature not in self.instances:
                self.instances[signature] = self.rules.inventory(running)
            self.inventories[did] = self.instances[signature]
        return self.inventories[did]

    def proposal(self, did, name, ranked):
        fixed = self.fixed.get(did, {})
        if name in fixed:
            return None
        inventory = self.inventory(did)
        for gain, i in ranked:
            if self.remaining == 0 and not self.paid.get(name, 0) & (1 << i):
                continue
            bundle = inventory.extend(fixed, name, i, self.remaining, self.paid)
            if bundle:
                return gain, bundle

    def include(self, did, bundle):
        current = self.fixed.setdefault(did, {})
        if any(p in current and current[p] != i for p, i in bundle.items()):
            return False
        extra = {p: i for p, i in bundle.items() if p not in current}
        cost = sum(not self.paid.get(p, 0) & (1 << i) for p, i in extra.items())
        if not extra or cost > self.remaining:
            return False
        if current:
            # Each bundle is legal by itself. Check that they also agree
            # on every final value touched by both sets of requirements.
            inv = self.inventory(did)
            domains = inv.domains.copy()
            if not all(inv.assign(domains, p, i) for p, i in (current | extra).items()):
                return False
        self.remaining -= cost
        current.update(extra)
        for p, i in extra.items():
            if p[0] != "plain":
                self.paid[p] = self.paid.get(p, 0) | (1 << i)
            self.rows.append(dict(deployment_id=did, ecosystem=p[0], package=p[1],
                                  version=self.rules.names[p][i]))
        return True


def joint(fleet, candidates, slots):
    plan = Selection(fleet, slots)
    groups = {}
    for did, name, ranked, priority in candidates:
        proposal = plan.proposal(did, name, ranked)
        if proposal:
            benefit, bundle = proposal
            identity = (did if name[0] == "plain" else "", tuple(sorted(bundle.items())))
            value, members = groups.get(identity, (0, set()))
            members.add(did)
            groups[identity] = value + benefit * priority // len(bundle), members

    for (_, items), (_, members) in sorted(groups.items(), key=lambda g: g[1][0], reverse=True):
        bundle = dict(items)
        for did in sorted(members):
            plan.include(did, bundle)

    # Overlaps may invalidate a proposal or make a different target affordable.
    # Repeat against the exact remaining budget, including zero-cost additions.
    progress = True
    while progress:
        progress = False
        for did, name, ranked, _ in candidates:
            proposal = plan.proposal(did, name, ranked)
            if proposal and plan.include(did, proposal[1]):
                progress = True
    return sorted(plan.rows, key=itemgetter("ecosystem", "package", "version"))


def validate_joint(fleet, moved, eligible, remaining, day):
    """Recheck saved upgrades without recalculating which policy scored highest."""
    checked = set()
    for did, changes in moved.items():
        running = fleet.running[did]
        final = running | changes
        identity = tuple(final.items()), tuple(changes)
        if identity in checked:
            continue
        checked.add(identity)
        for name, v in final.items():
            for dep, (lo, hi) in fleet.catalog[name].needs[v].items():
                if name in changes or dep in changes:
                    require(dep in final)
                    order = version(dep[0], final[dep])
                    require((lo is None or lo <= order) and (hi is None or order < hi))
    if not remaining:
        return

    selection = None
    exclusions = {}
    for did in eligible:
        accepted = fleet.timeline.accepted(did, day)
        for p, current in fleet.running[did].items():
            if p in moved.get(did, {}):
                continue
            package = fleet.catalog[p]
            held = package.coverage[current]
            if accepted:
                held = held.difference(accepted)
            if not held:
                continue
            if selection is None:
                selection = Selection(fleet, remaining)
                for d, changes in moved.items():
                    fixed = {q: selection.rules.index[q][v] for q, v in changes.items()}
                    selection.fixed[d] = fixed
                    for q, i in fixed.items():
                        if q[0] != "plain":
                            selection.paid[q] = selection.paid.get(q, 0) | (1 << i)
            start = selection.rules.index[p][current]
            blocked = excluded(package, fleet.running[did], exclusions)
            targets = ((0, i) for i, v in enumerate(selection.rules.names[p])
                       if i > start and v not in blocked and not held <= package.coverage[v])
            require(selection.proposal(did, p, targets) is None)
