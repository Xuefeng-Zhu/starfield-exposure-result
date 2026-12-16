"""Choose one target per eligible package, then allocate the day's slots."""
from bisect import bisect_left
from collections import defaultdict

from schema import version


def targets(releases, advisories, risk):
    # Membership can change only at a range boundary. For each distinct
    # coverage set retain its newest release, which dominates older ties.
    versions = sorted(releases, key=version)
    numbers = list(map(version, versions))
    changes = defaultdict(list)
    for aid, adv in advisories.items():
        for span in adv["ranges"]:
            lo, hi = span["introduced"], span["fixed"]
            begin = 0 if lo is None else bisect_left(numbers, version(lo))
            end = len(numbers) if hi is None else bisect_left(numbers, version(hi))
            if begin < end:
                changes[begin].append((aid, 1))
                changes[end].append((aid, -1))
    counts = defaultdict(int)
    active = 0
    choices = {}
    for i, v in enumerate(versions):
        for aid, delta in changes.get(i, ()):
            counts[aid] += delta
            if counts[aid]:
                active |= risk.bit[aid]
            else:
                active &= ~risk.bit[aid]
        if i + 1 == len(versions) or i + 1 in changes:
            choices[active] = v
    return choices


def plan(state, day, slots):
    if not slots:
        return []
    ranked, options, cache = [], {}, {}
    risk = state.risk
    for d, row in state.deployments.items():
        if day % 7 not in row["windows"]:
            continue
        # A missed slot is more costly if the next window is far away.
        wait = min((w - day - 1) % 7 + 1 for w in row["windows"])
        priority = row["criticality"] * (10 + wait)
        for package, dates in risk.deadlines.get(d, {}).items():
            running = state.inventory[d][package]
            if package not in options:
                choices = targets(state.releases[package], state.by_package[package], risk)
                options[package] = [(v, affected, risk.weight(affected))
                                    for affected, v in choices.items()]
            active = late = soon = 0
            for due, mask in dates.items():
                active |= mask
                if day > due:
                    late |= mask
                elif due < day + 5:
                    soon |= mask
            key = package, running, active, late, soon
            if key not in cache:
                current = risk.weight(active)
                best = None
                for v, affected, cost in options[package]:
                    if version(v) <= version(running) or not active & ~affected:
                        continue
                    # Newly opened exposures pay the ordinary weight. Retained
                    # ones keep overdue and near-deadline priority.
                    closed = active & ~affected
                    gain = (current - cost + 4 * risk.weight(late & closed)
                            + 2 * risk.weight(soon & closed))
                    choice = (gain, version(v), v)
                    if best is None or choice > best:
                        best = choice
                cache[key] = best
            if cache[key] is not None:
                gain, _, v = cache[key]
                ranked.append((-gain * priority, d, package, v))
    ranked.sort()
    return [dict(deployment_id=d, package=p, version=v)
            for _, d, p, v in ranked[:slots]]
