"""Choose one target per eligible package, then allocate the day's slots."""
from bisect import bisect_left
from collections import defaultdict

from bundles import compatible_plan, broken
from versions import version


def targets(state, package, all_versions=False):
    eco = package[0]
    releases, advisories = state.releases[package], state.by_package[package]
    risk = state.risk
    # The fast pass keeps the newest spelling per coverage set. If it
    # violates dependencies the second pass considers every legal target.
    numbers = sorted(releases.keys() - state.yanked.get(package, set()))
    versions = [releases[n] for n in numbers]
    changes = defaultdict(list)
    for aid, adv in advisories.items():
        for span in adv["ranges"]:
            lo, hi = span["introduced"], span["fixed"]
            begin = 0 if lo is None else bisect_left(numbers, version(eco, lo))
            end = len(numbers) if hi is None else bisect_left(numbers, version(eco, hi))
            if begin < end:
                changes[begin].append((aid, 1))
                changes[end].append((aid, -1))
    counts = defaultdict(int)
    active = 0
    choices = {}
    full = []
    for i, v in enumerate(versions):
        for aid, delta in changes.get(i, ()):
            counts[aid] += delta
            if counts[aid]:
                active |= risk.bit[aid]
            else:
                active &= ~risk.bit[aid]
        if all_versions:
            full.append((v, active))
        elif i + 1 == len(versions) or i + 1 in changes:
            choices[active] = v
    return full if all_versions else [(v, affected) for affected, v in choices.items()]


def plan(state, day, slots):
    # Priority changes only when a window, freeze or deadline boundary
    # passes. Keep one result per weekday between relevant fleet changes.
    weekday = day % 7
    frozen = frozenset(d for d, intervals in state.frozen.items()
                       if any(lo <= day <= hi for lo, hi in intervals))
    signature = slots, frozen, sum(t <= day for t in state.transitions)
    cached = state.plan_cache.get(weekday)
    if cached is None or cached[0] != signature:
        cached = signature, select(state, day, slots)
        state.plan_cache[weekday] = cached
    return cached[1]


def select(state, day, slots, constrained=False):
    if not slots:
        return []
    groups = defaultdict(list)
    nominations = []
    options, cache = {}, {}
    risk = state.risk
    for d, row in state.deployments.items():
        if day % 7 not in row["windows"]:
            continue
        if any(start <= day <= end for start, end in state.frozen.get(d, ())):
            continue
        # A missed slot is more costly if the next window is far away.
        wait = min((w - day - 1) % 7 + 1 for w in row["windows"])
        priority = row["criticality"] * (10 + wait)
        for package, dates in risk.deadlines.get(d, {}).items():
            eco, name = package
            running = version(eco, state.inventory[d][package])
            if package not in options:
                choices = targets(state, package, constrained)
                options[package] = [(v, affected, risk.weight(affected))
                                    for v, affected in choices]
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
                ranked = []
                for v, affected, cost in options[package]:
                    if version(eco, v) <= running or not active & ~affected:
                        continue
                    # Newly opened exposures pay the ordinary weight. Retained
                    # ones keep overdue and near-deadline priority.
                    closed = active & ~affected
                    gain = (current - cost + 4 * risk.weight(late & closed)
                            + 2 * risk.weight(soon & closed))
                    choice = (gain, version(eco, v), v)
                    ranked.append(choice)
                cache[key] = sorted(ranked, reverse=True)
            if cache[key]:
                gain, _, v = cache[key][0]
                if constrained:
                    nominations.append((gain * priority, d, package,
                                        tuple(n for _, n, _ in cache[key])))
                    continue
                # Plain slot ties retain stage 1 deployment/package order.
                slot = (d if eco == "plain" else "", package, v)
                groups[slot].append((gain * priority, d))
    if constrained:
        return compatible_plan(state, slots, nominations)
    upgrades = allocate(groups, slots)
    if state.needs:
        # The initial selection can be accepted as-is when compatible.
        # It covers every eligible pair if it costs fewer than slots.
        selected = defaultdict(dict)
        for item in upgrades:
            p = item["ecosystem"], item["package"]
            selected[item["deployment_id"]][p] = version(p[0], item["version"])
        for d, moves in selected.items():
            running = {p: version(p[0], v) for p, v in state.inventory[d].items()}
            if broken(state.needs, running, moves):
                return select(state, day, slots, True)
    return upgrades


def allocate(groups, slots):
    """A deployment nominates its best closure. Rank shared targets by total gain."""
    ranked = sorted(groups, key=lambda k: (-sum(g for g, _ in groups[k]), k))
    return [dict(deployment_id=d, ecosystem=eco, package=name, version=v)
            for slot in ranked[:slots]
            for _, (eco, name), v in [slot]
            for _, d in sorted(groups[slot])]
