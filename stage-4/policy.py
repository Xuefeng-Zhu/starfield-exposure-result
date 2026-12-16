"""Choose one target per eligible package, then allocate the day's slots."""
from bisect import bisect_left
from collections import defaultdict

from bundles import Constraints, compatible_plan, broken
from schema import require, valid_version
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
        if adv.get("withdrawn_day") is not None:
            continue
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


def frozen_on(state, day):
    return frozenset(d for d, intervals in state.frozen.items()
                     if any(lo <= day <= hi for lo, hi in intervals))


def validate_plan(state, day, slots, upgrades):
    """Verify decisions in the journal against the state just before the plan."""
    require(type(upgrades) is list)
    frozen = frozen_on(state, day)
    # A validated list contains only records of strings. Exact list equality
    # is sufficient when no planning inputs except the calendar have changed.
    # A full plan has no fill obligation. Its legality cannot be changed
    # by a new advisory, flag, acceptance, or release. Inventory, settings
    # and yank changes invalidate this separate cache.
    weekday = day % 7
    blocked = frozen.union(d for d, row in state.deployments.items()
                           if weekday not in row["windows"])
    if state.last_full == (slots, blocked, upgrades):
        return
    cache_key = ("verified", weekday, sum(t <= day for t in state.transitions)
                 if state.history.acceptances else 0)
    if state.plan_cache.get(cache_key) == (slots, frozen, upgrades):
        return
    selected = defaultdict(dict)
    paid = set()
    remaining = slots
    for item in upgrades:
        require(type(item) is dict and item.keys() == {
            "deployment_id", "ecosystem", "package", "version"})
        d = item["deployment_id"]
        p = item["ecosystem"], item["package"]
        require(type(d) is str and type(p[0]) is str and type(p[1]) is str)
        require(d in state.deployments and day % 7 in state.deployments[d]["windows"]
                and d not in frozen and p in state.inventory[d] and p not in selected[d])
        n = valid_version(p[0], item["version"])
        require(n > version(p[0], state.inventory[d][p])
                and state.releases[p].get(n) == item["version"]
                and n not in state.yanked.get(p, ()))
        if p[0] == "plain":
            remaining -= 1
        else:
            paid.add((p, n))
        selected[d][p] = n
    remaining -= len(paid)
    require(remaining >= 0)

    constraints = None
    options = {}
    for d, row in state.deployments.items():
        if day % 7 not in row["windows"] or d in frozen:
            continue
        fixed = selected.get(d, {})
        if not fixed and not remaining:
            continue
        running = {p: version(p[0], v) for p, v in state.inventory[d].items()}
        require(broken(state.needs, running, fixed) is None)
        if not remaining:
            continue
        # Any legal additional closing set contains a target for at least
        # one still-open pair. Check feasibility without reranking the fleet.
        accepted = state.history.accepted(d, day, state.risk.bit)
        for p, dates in state.risk.deadlines.get(d, {}).items():
            if p in fixed:
                continue
            if p not in options:
                options[p] = [(version(p[0], v), mask) for v, mask in targets(state, p, True)]
            active = 0
            for mask in dates.values():
                active |= mask
            active &= ~accepted
            choices = [n for n, mask in options[p] if n > running[p] and active & ~mask]
            if choices:
                if constraints is None:
                    constraints = Constraints(state)
                require(not constraints.solve(running, fixed, p, choices, paid, remaining))
    if remaining:
        state.plan_cache[cache_key] = slots, frozen, upgrades
    else:
        state.last_full = slots, blocked, upgrades


def plan(state, day, slots):
    # Priority changes only when a window, freeze or deadline boundary
    # passes. Keep one result per weekday between relevant fleet changes.
    weekday = day % 7
    frozen = frozen_on(state, day)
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
        accepted = state.history.accepted(d, day, risk.bit)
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
            active &= ~accepted
            if not active:
                continue
            key = package, running, active, late, soon, accepted
            if key not in cache:
                current = risk.weight(active)
                ranked = []
                for v, affected, cost in options[package]:
                    if version(eco, v) <= running or not active & ~affected:
                        continue
                    # Newly opened exposures pay the ordinary weight. Retained
                    # ones keep overdue and near-deadline priority.
                    closed = active & ~affected
                    if affected & accepted:
                        cost = risk.weight(affected & ~accepted)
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
