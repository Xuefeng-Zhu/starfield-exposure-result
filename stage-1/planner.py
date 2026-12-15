"""Choose distinct upgrades by estimated avoidable risk before the next window."""
from heapq import nlargest

from contract import version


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
            penalties = []
            current = 0
            for aid in held:
                due = fleet.open[did][aid][1]
                late_days = min(wait, max(0, day + wait - 1 - due))
                current += weights[aid]
                if late_days:
                    extra = 4 * weights[aid] * late_days // wait
                    penalties.append((aid, extra))
                    current += extra
            key = name, v, tuple(penalties)
            if key not in choices:
                choices[key] = best_target(options[name], version(v), held, penalties)
            target = choices[key]
            if target is not None:
                benefit = (current + target[0]) * deployment["criticality"]
                # Give scarce windows a modest premium over a month of risk.
                ranking.append((benefit * (wait + 30), did, name, target[2]))
    return [dict(deployment_id=did, package=name, version=v)
            for _, did, name, v in nlargest(slots, ranking)]
