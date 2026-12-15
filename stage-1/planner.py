"""Choose distinct upgrades by estimated avoidable risk before the next window."""
from heapq import nlargest

from contract import fields, require, version


def urgency(a, day):
    # Scale by 1000 to retain integer precision for likelihood. Unflagged
    # advisories have less remaining near-term uncertainty as they age.
    severity = a["severity"]
    if a["exploited_day"] is not None:
        return severity * 10000
    age = day - a["published_day"]
    return severity * (1000 + 3 * a["likelihood"] * 10 // (10 + age))


def targets(package, weights):
    # With equivalent exposure sets prefer the newest release. This also
    # leaves the most deployments able to reach that set by upgrading.
    latest = {}
    for v, affected in package.coverage.items():
        latest[affected] = v
    return [(version(v), v, affected, sum(weights[a] for a in affected))
            for affected, v in latest.items()]


def best_target(options, current, held, penalties):
    best = None
    for number, v, affected, risk in options:
        if number <= current or held <= affected:
            continue
        # A continuing exposure keeps its deadline. A new one starts today.
        residual = risk + sum(extra for aid, extra in penalties if aid in affected)
        choice = -residual, number, v
        if best is None or choice > best:
            best = choice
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
                options[name] = targets(package, weights)
            deadlines = fleet.open[did]
            key = name, v, wait, tuple(deadlines[a][1] for a in held)
            if key not in choices:
                choices[key] = evaluate(options[name], v, held, deadlines, weights, day, wait)
            choice = choices[key]
            if choice is not None:
                benefit, target = choice
                # Give scarce windows a modest premium over a month of risk.
                priority = benefit * deployment["criticality"] * (wait + 30)
                ranking.append((priority, did, name, target))
    return [dict(deployment_id=did, package=name, version=v)
            for _, did, name, v in nlargest(slots, ranking)]


def evaluate(options, v, held, deadlines, weights, day, wait):
    penalties = []
    current = 0
    for aid in held:
        due = deadlines[aid][1]
        late_days = min(wait, max(0, day + wait - 1 - due))
        current += weights[aid]
        if late_days:
            extra = 4 * weights[aid] * late_days // wait
            penalties.append((aid, extra))
            current += extra
    target = best_target(options, version(v), held, penalties)
    if target is not None:
        return current + target[0], target[2]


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
