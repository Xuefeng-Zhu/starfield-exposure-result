"""Choose distinct upgrades by estimated avoidable risk before the next window."""
from heapq import nlargest
from itertools import accumulate

from contract import fields, require, version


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
            if i > running and continuing < len(held):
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
    ranking = []
    for did, deployment in fleet.deployments.items():
        windows = deployment["windows"]
        if day % 7 not in windows:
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
                ranking.append((priority, did, name, target))
    return [dict(deployment_id=did, package=name, version=v)
            for _, did, name, v in nlargest(slots, ranking)]


def validate_plan(fleet, day, slots, recorded):
    """Verify feasibility against the inventory as it stood at plan time."""
    require(type(recorded) is list and len(recorded) <= slots)
    used = set()
    for row in recorded:
        fields(row, ("deployment_id", "package", "version"))
        did, name, target = row["deployment_id"], row["package"], row["version"]
        require(all(type(s) is str for s in (did, name, target)))
        require(did in fleet.running and name in fleet.running[did])
        require(day % 7 in fleet.deployments[did]["windows"] and (did, name) not in used)
        require(target in fleet.catalog[name].releases)
        require(version(target) > version(fleet.running[did][name]))
        used.add((did, name))
    if len(used) == slots:
        return
    checked = set()
    for did, running in fleet.running.items():
        if day % 7 not in fleet.deployments[did]["windows"]:
            continue
        for name, v in running.items():
            if (did, name) in used or (name, v) in checked:
                continue
            coverage = fleet.catalog[name].coverage
            held = coverage[v]
            if held:
                require(all(version(w) <= version(v) or held <= affected
                            for w, affected in coverage.items()))
            checked.add((name, v))
