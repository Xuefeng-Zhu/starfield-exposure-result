from bisect import bisect_left
from collections import Counter
from versions import number


def catalog(state):
    """Bit i in each advisory mask denotes an affected release, including yanks."""
    records = {}
    for package, values in state["releases"].items():
        versions = sorted((number(package[0], v), v) for v in values)
        names = [v for key, v in versions]
        ordered = [key for key, v in versions]
        allowed = sum(1 << i for i, v in enumerate(names)
                      if (package, v) not in state["yanked"])
        records[package] = (names, ordered, allowed, {})
    for aid, advisory in state["advisories"].items():
        package = advisory["ecosystem"], advisory["package"]
        if package not in records:
            continue
        names, ordered, _, masks = records[package]
        mask = 0
        for interval in advisory["ranges"]:
            lo, hi = interval["introduced"], interval["fixed"]
            first = 0 if lo is None else bisect_left(ordered, number(package[0], lo))
            stop = len(names) if hi is None else bisect_left(ordered, number(package[0], hi))
            mask |= (1 << stop) - (1 << first)
        masks[aid] = mask
    return records


def upgrade(d, p, v):
    return {"deployment_id": d, "ecosystem": p[0], "package": p[1], "version": v}


def wait_days(day, windows, freezes):
    """Bound forecasts to the next two weeks, using only already announced freezes."""
    for gap in range(1, 15):
        at = day + gap
        if at % 7 in windows and not any(a <= at <= b for a, b in freezes):
            return gap
    return 14


def choose(state, day, slots):
    """Rank the combined benefit of all deployments covered by each paid slot."""
    if not slots:
        return []
    table = catalog(state)
    installed = Counter(p for dep in state["deployments"].values() for p in dep["packages"])
    # When a different deployment can only join later, waiting can
    # consolidate work across windows. Forecast demand from known exposures.
    later = Counter()
    for d, aid in state["open"]:
        dep = state["deployments"][d]
        if day % 7 in dep["windows"] or (day + 1) % 7 not in dep["windows"]:
            continue
        if any(a <= day + 1 <= b for a, b in state["freezes"].get(d, ())):
            continue
        adv = state["advisories"][aid]
        p = adv["ecosystem"], adv["package"]
        if p[0] == "plain":
            continue
        _, ordered, allowed, masks = table[p]
        pos = bisect_left(ordered, number(p[0], dep["packages"][p]))
        fixes = allowed & (-2 << pos) & ~masks[aid]
        if fixes:
            later[p, fixes.bit_length() - 1] += dep["criticality"] * adv["severity"]

    groups = {}
    for d, dep in state["deployments"].items():
        freezes = state["freezes"].get(d, ())
        windows = dep["windows"]
        if day % 7 not in windows or any(a <= day <= b for a, b in freezes):
            continue
        gap = wait_days(day, windows, freezes)
        for p, current in dep["packages"].items():
            names, ordered, allowed, masks = table[p]
            pos = bisect_left(ordered, number(p[0], current))
            newer = allowed & (-2 << pos)
            if not newer:
                continue
            # Prefer a target without new exposures. Still honor mandatory
            # closures if all available fixes introduce another exposure.
            clean = newer
            fixes = 0
            weights = []
            for aid, mask in masks.items():
                if mask & (1 << pos):
                    fixes |= newer & ~mask
                    due = state["open"][d, aid]
                    adv = state["advisories"][aid]
                    late = min(14, max(0, day + 13 - due))
                    impact = adv["severity"] * (14 + 4 * late) * (10 + gap)
                    if adv["exploited_day"] is not None:
                        impact *= 10
                    weights.append((mask, impact))
                else:
                    clean &= ~mask
            if fixes:
                candidates = (clean & fixes) or fixes
                target = candidates.bit_length() - 1
                benefit = sum(w for mask, w in weights if not (mask >> target) & 1)
                # A partial fix is likely to consume a second slot later.
                if any((mask >> target) & 1 for mask, _ in weights):
                    benefit //= 4
                value = dep["criticality"] * benefit
                if gap == 1 and later[p, target]:
                    value = value * 800 // (later[p, target] + 800)
            elif clean:
                target = clean.bit_length() - 1
                value = 0
            else:
                continue
            # One preferred target per deployment-package makes groups disjoint.
            # Unexposed members can join for free without counting as a fix.
            group = (p, names[target], d if p[0] == "plain" else "")
            prevention = dep["criticality"] * installed[p] * gap * (target - pos)
            groups.setdefault(group, []).append((d, bool(fixes), value, prevention))

    ranking = []
    for group, members in groups.items():
        benefit = sum(m[2] for m in members)
        prevention = sum(m[3] for m in members)
        required = any(m[1] for m in members)
        ranking.append((-required, -benefit, -prevention, group))

    plan = []
    for _, _, _, group in sorted(ranking)[:slots]:
        p, version, _ = group
        for d, *_ in sorted(groups[group]):
            plan.append(upgrade(d, p, version))
    return plan
