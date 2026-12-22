from collections import Counter
from bisect import bisect_left


def version(value):
    return tuple(map(int, value.split(".")))


def catalog(releases, advisories):
    """For each advisory, bit i indicates that release i is affected."""
    records = {}
    for package, values in releases.items():
        names = sorted(values, key=version)
        records[package] = (names, {v: i for i, v in enumerate(names)},
                            [version(v) for v in names], {})
    for aid, advisory in advisories.items():
        package = advisory["package"]
        if package not in records:
            continue
        names, index, ordered, masks = records[package]
        mask = 0
        for interval in advisory["ranges"]:
            lo, hi = interval["introduced"], interval["fixed"]
            first = 0 if lo is None else bisect_left(ordered, version(lo))
            stop = len(names) if hi is None else bisect_left(ordered, version(hi))
            mask |= (1 << stop) - (1 << first)
        masks[aid] = mask
    return records


def choose(state, day, slots):
    """Rank fixes by projected risk and next-window delay, then use spare slots."""
    if not slots:
        return []
    table = catalog(state["releases"], state["advisories"])
    installed = Counter(p for dep in state["deployments"].values() for p in dep["packages"])
    choices = []
    for d, dep in state["deployments"].items():
        if day % 7 not in dep["windows"]:
            continue
        gap = min((w - day) % 7 or 7 for w in dep["windows"])
        for p, current in dep["packages"].items():
            names, index, _, masks = table[p]
            pos = index[current]
            newer = (1 << len(names)) - (2 << pos)
            if not newer:
                continue
            # Each bit denotes a version. Retain targets that introduce no
            # new exposure, but allow a required closure even if none are clean.
            clean = newer
            fixes = 0
            weights = []
            for aid, mask in masks.items():
                if mask & (1 << pos):
                    fixes |= newer & ~mask
                    due = state["open"][d, aid]
                    adv = state["advisories"][aid]
                    severity = adv["severity"]
                    # Estimate overdue exposure-days.
                    late = min(14, max(0, day + 14 - 1 - due))
                    impact = severity * (14 + 4 * late) * (10 + gap)
                    if adv["exploited_day"] is not None:
                        impact *= 10
                    weights.append((mask, impact))
                else:
                    clean &= ~mask
            if fixes:
                candidates = (clean & fixes) or fixes
                target = candidates.bit_length() - 1
                benefit = sum(w for mask, w in weights if not (mask >> target) & 1)
                # A still-exposed target may require another slot soon.
                if any((mask >> target) & 1 for mask, _ in weights):
                    benefit //= 4
                priority = (1, dep["criticality"] * benefit)
            elif clean:
                # Spare slots favor prevalent packages with larger version gaps.
                target = clean.bit_length() - 1
                priority = (0, dep["criticality"] * installed[p] * gap * (target - pos))
            else:
                continue
            choices.append((-priority[0], -priority[1], d, p, names[target]))
    return [{"deployment_id": d, "package": p, "version": v}
            for _, _, d, p, v in sorted(choices)[:slots]]
