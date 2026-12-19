"""Plan from the last scans and the feed available at request time."""
from bisect import bisect_left
from functools import lru_cache
from itertools import accumulate


@lru_cache(maxsize=16384)
def number(v):
    return tuple(map(int, v.split('.')))


def ranges(versions, advisory):
    """Union on released version indices, including adjacent intervals."""
    pieces = []
    for r in advisory['ranges']:
        lo = bisect_left(versions, number(r['introduced'])) if r['introduced'] else 0
        hi = bisect_left(versions, number(r['fixed'])) if r['fixed'] else len(versions)
        if lo < hi:
            pieces.append((lo, hi))
    merged = []
    for lo, hi in sorted(pieces):
        if merged and lo <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(hi, merged[-1][1]))
        else:
            merged.append((lo, hi))
    return merged


def choose(day, slots, deployments, releases, advisories, exposures):
    if not slots:
        return []
    numeric = {p: list(map(number, vs)) for p, vs in releases.items()}
    positions = {p: {v: i for i, v in enumerate(vs)} for p, vs in releases.items()}
    # A difference array computes the whole feed's risk for each version once.
    delta = {p: [0] * (len(vs) + 1) for p, vs in releases.items()}
    marks = {p: [0] * len(diff) for p, diff in delta.items()}
    spans, weights = {}, {}
    for bit, (a, adv) in enumerate(advisories.items()):
        p = adv['package']
        if p not in numeric:
            continue
        flag = adv['exploited_day']
        factor = 10000 if flag is not None and flag <= day else 1000 + 3 * adv['likelihood']
        value = weights[a] = adv['severity'] * factor
        spans[a] = ranges(numeric[p], adv)
        for lo, hi in spans[a]:
            delta[p][lo] += value
            delta[p][hi] -= value
            marks[p][lo] ^= 1 << bit
            marks[p][hi] ^= 1 << bit

    # Cheapest strictly newer target at every position.
    risks, targets, can_fix = {}, {}, {}
    for p, diff in delta.items():
        risk = risks[p] = list(accumulate(diff[:-1]))
        # XOR turns interval endpoints into membership masks. The suffix
        # intersection identifies even zero-severity exposures we can fix.
        active = []
        mask = 0
        for mark in marks[p][:-1]:
            mask ^= mark
            active.append(mask)
        best = len(risk) - 1
        fix = can_fix[p] = [False] * len(risk)
        common = active[best] if active else 0
        target = targets[p] = [best] * len(risk)
        for i in reversed(range(best)):
            fix[i] = bool(active[i] & ~common)
            common &= active[i]
            target[i] = best
            if risk[i] < risk[best]:
                best = i

    # Give partial credit for avoiding an imminent fivefold overdue cost.
    extra = {}
    for (d, a), due in exposures.items():
        if due < day + 6:
            extra.setdefault((d, advisories[a]['package']), []).append((a, due))

    ranked = []
    for d, dep in deployments.items():
        windows = dep['windows']
        if day % 7 not in windows:
            continue
        wait = min((w - day) % 7 or 7 for w in windows)
        for row in dep['packages']:
            p = row['package']
            i = positions[p][row['version']]
            j = targets[p][i]
            if not can_fix[p][i]:
                continue
            risk = risks[p]
            gain = risk[i] - risk[j]
            for a, due in extra.get((d, p), ()):
                if not any(lo <= j < hi for lo, hi in spans[a]):
                    gain += weights[a] * max(0, 6 - max(0, due - day + 1)) * 4 // 6
            priority = dep['criticality'] * gain * (9 + wait)
            ranked.append((-priority, d, p, releases[p][j]))
    return [dict(deployment_id=d, package=p, version=v)
            for _, d, p, v in sorted(ranked)[:slots]]
