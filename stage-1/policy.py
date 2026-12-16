"""Choose one target per eligible package, then allocate the day's slots."""
from bisect import bisect_left
from collections import defaultdict

from schema import version


def targets(releases, advisories):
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
    active = set()
    choices = {}
    for i, v in enumerate(versions):
        for aid, delta in changes.get(i, ()):
            counts[aid] += delta
            if counts[aid]:
                active.add(aid)
            else:
                active.discard(aid)
        if i + 1 == len(versions) or i + 1 in changes:
            choices[frozenset(active)] = v
    return choices


def plan(state, day, slots):
    if not slots:
        return []
    ranked, options, cache = [], {}, {}
    costs = {a: adv["severity"] * (10 if adv["exploited_day"] is not None else 1)
             for a, adv in state.advisories.items()}
    for d, row in state.deployments.items():
        if day % 7 not in row["windows"]:
            continue
        # A missed slot is more costly if the next window is far away.
        wait = min((w - day - 1) % 7 + 1 for w in row["windows"])
        priority = row["criticality"] * (10 + wait)
        groups = defaultdict(dict)
        for a, (_, due) in state.open[d].items():
            groups[state.advisories[a]["package"]][a] = due
        for package, due_dates in groups.items():
            running = state.inventory[d][package]
            if package not in options:
                choices = targets(state.releases[package], state.by_package[package])
                options[package] = [(v, affected, sum(costs[a] for a in affected))
                                    for affected, v in choices.items()]
            # Retained exposures keep their original deadline. Newly opened
            # ones pay the ordinary weight. Include zero and negative gains
            # in the ranking so a legal closure is never overlooked.
            extra = {a: costs[a] * (4 if day > due else 2 if due < day + 5 else 0)
                     for a, due in due_dates.items() if due < day + 5}
            key = package, running, frozenset(extra.items())
            if key not in cache:
                current = sum(costs[a] for a in due_dates) + sum(extra.values())
                best = None
                for v, affected, cost in options[package]:
                    if version(v) <= version(running) or affected.issuperset(due_dates):
                        continue
                    retained = sum(bonus for a, bonus in extra.items() if a in affected)
                    choice = (current - cost - retained, version(v), v)
                    if best is None or choice > best:
                        best = choice
                cache[key] = best
            if cache[key] is not None:
                gain, _, v = cache[key]
                ranked.append((-gain * priority, d, package, v))
    ranked.sort()
    return [dict(deployment_id=d, package=p, version=v)
            for _, d, p, v in ranked[:slots]]
