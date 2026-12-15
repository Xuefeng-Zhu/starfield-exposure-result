"""Choose distinct upgrades by estimated avoidable risk before the next window."""
from heapq import nlargest
from itertools import accumulate, groupby
from operator import itemgetter

from contract import require, check_version
from versions import ECOSYSTEMS, version


def urgency(a, day):
    # Scale by 1000 to retain integer precision for likelihood. Unflagged
    # advisories have less remaining near-term uncertainty as they age.
    severity = a["severity"]
    if a["exploited_day"] is not None:
        return severity * 10000
    age = day - a["published_day"]
    return severity * (1000 + 3 * a["likelihood"] * 10 // (10 + age))


class Targets:
    """Score all releases with a sweep of the advisory boundaries."""
    def __init__(self, package, weights):
        self.versions = list(package.coverage)
        self.index = {v: i for i, v in enumerate(self.versions)}
        self.spans = package.spans
        self.weights = weights
        self.yanked = package.yanked
        change = [0] * (len(self.versions) + 1)
        for aid, spans in self.spans.items():
            for left, right in spans:
                change[left] += weights[aid]
                change[right] -= weights[aid]
        self.base = list(accumulate(change))

    def evaluate(self, v, held, deadlines, day, wait):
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
        running = self.index[v]
        continuing = late = 0
        for i in range(n):
            continuing += count[i]
            late += penalty[i]
            if i > running and continuing < len(held) and self.versions[i] not in self.yanked:
                benefit = current - self.base[i] - late
                # Newest wins ties. New exposures have no overdue premium.
                if best is None or benefit >= best[0]:
                    best = benefit, self.versions[i]
        return best


def upgrades(fleet, day, slots):
    if not slots:
        return []
    weights = {a: urgency(row, day) for a, row in fleet.advisories.items()}
    options, choices = {}, {}
    groups = {}
    for did, deployment in fleet.deployments.items():
        windows = deployment["windows"]
        if not fleet.windowed(did, day):
            continue
        wait = min((w - day) % 7 or 7 for w in windows)
        for name, v in fleet.running[did].items():
            package = fleet.catalog[name]
            held = package.coverage[v]
            if not held:
                continue
            if name not in options:
                options[name] = Targets(package, weights)
            deadlines = fleet.open[did]
            key = name, v, wait, tuple(deadlines[a][1] for a in held)
            if key not in choices:
                choices[key] = options[name].evaluate(v, held, deadlines, day, wait)
            choice = choices[key]
            if choice is not None:
                benefit, target = choice
                # Give scarce windows a modest premium over a month of risk.
                priority = benefit * deployment["criticality"] * (wait + 30)
                slot = slot_id(did, name, target)
                if slot not in groups:
                    groups[slot] = [0, []]
                group = groups[slot]
                group[0] += priority
                group[1].append(did)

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
            charged.add(slot_id(did, name, target))
            rows.append(dict(deployment_id=did, ecosystem=eco, package=package, version=target))
    require(len(charged) <= slots)
    if len(charged) < slots:
        check_remaining(fleet, eligible, used)
    return rows


def check_remaining(fleet, eligible, used):
    checked = set()
    for did, running in fleet.running.items():
        if did not in eligible:
            continue
        for name, v in running.items():
            if (did, name) in used or (name, v) in checked:
                continue
            package = fleet.catalog[name]
            held = package.coverage[v]
            if held:
                current = version(name[0], v)
                require(all(w in package.yanked or version(name[0], w) <= current
                            or held <= affected for w, affected in package.coverage.items()))
            checked.add((name, v))
