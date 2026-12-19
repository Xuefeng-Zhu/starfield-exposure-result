"""Value a maintenance slot across all its eligible deployments."""
from bisect import bisect_left
from collections import defaultdict
from itertools import accumulate

from versions import key


def package(row):
    return row['ecosystem'], row['package']


def ranges(versions, advisory):
    """Merge overlapping ranges so each advisory counts only once per release."""
    eco = advisory['ecosystem']
    pieces = []
    for r in advisory['ranges']:
        lo = bisect_left(versions, key(eco, r['introduced'])) if r['introduced'] else 0
        hi = bisect_left(versions, key(eco, r['fixed'])) if r['fixed'] else len(versions)
        if lo < hi:
            pieces.append((lo, hi))
    merged = []
    for lo, hi in sorted(pieces):
        if merged and lo <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(hi, merged[-1][1]))
        else:
            merged.append((lo, hi))
    return merged


def index_feed(day, releases, advisories, yanked):
    values = {p: [key(p[0], v) for v in vs] for p, vs in releases.items()}
    delta = {p: [0] * (len(vs) + 1) for p, vs in releases.items()}
    marks = {p: [0] * len(diff) for p, diff in delta.items()}
    info = {}
    for bit, (a, adv) in enumerate(advisories.items()):
        p = package(adv)
        if p not in values:
            continue
        # Priority estimates, in thousandths. An observed flag takes precedence
        # over likelihood. Discount the latter as the advisory ages unflagged.
        flag = adv['exploited_day']
        age = day - adv['published_day']
        factor = 10000 if flag is not None and flag <= day else 1000 + 30 * adv['likelihood'] // (10 + age)
        weight = adv['severity'] * factor
        info[a] = p, 1 << bit, weight
        for lo, hi in ranges(values[p], adv):
            delta[p][lo] += weight
            delta[p][hi] -= weight
            marks[p][lo] ^= 1 << bit
            marks[p][hi] ^= 1 << bit

    catalog = {}
    for p, vs in releases.items():
        risk = list(accumulate(delta[p][:-1]))
        active = []
        mask = 0
        for change in marks[p][:-1]:
            mask ^= change
            active.append(mask)

        # Scan backwards for the lowest-risk newer target, newest on ties.
        # The intersection tracks advisories all legal newer releases retain,
        # independently of severity, so even a zero-weight fix can use a slot.
        options = {}
        best, common = None, -1
        for i in reversed(range(len(vs))):
            if best is not None:
                options[values[p][i]] = (vs[best], risk[i], risk[best], active[best],
                                          bool(active[i] & ~common))
            if (*p, vs[i]) not in yanked:
                common &= active[i]
                if best is None or risk[i] < risk[best]:
                    best = i
        catalog[p] = options
    return catalog, info


def choose(day, slots, deployments, releases, advisories, exposures, yanked, frozen):
    if not slots:
        return []
    catalog, info = index_feed(day, releases, advisories, yanked)
    extra = defaultdict(list)
    for (d, a), due in exposures.items():
        if due < day + 6:
            p, bit, weight = info[a]
            # Additional overdue cost averaged over the next six days.
            late_days = 6 - max(0, due - day + 1)
            extra[d, p].append((bit, weight * late_days * 4 // 6))

    groups = defaultdict(list)
    free = defaultdict(list)
    for d, dep in deployments.items():
        if d in frozen:
            continue
        windows = dep['windows']
        wait = min((w - day) % 7 or 7 for w in windows)
        today = day % 7 in windows
        for row in dep['packages']:
            p = package(row)
            option = catalog[p].get(key(p[0], row['version']))
            if option is None:
                continue
            target, before, after, active, fixable = option
            shared = p[0] != 'plain'
            if not fixable:
                # A paid target with no known risk can also bring this
                # deployment up to date without consuming another slot.
                if today and shared and not after:
                    free[p, target].append(d)
                continue

            gain = before - after + sum(cost for bit, cost in extra.get((d, p), ())
                                        if not active & bit)
            if after and wait <= 2:
                gain //= 2

            owner = None if shared else d
            groups[p, target, owner].append((dep['criticality'] * gain, d, windows))

    deferred = forecast(day, slots, groups)
    ranked = []
    for slot, rows in groups.items():
        p, target, _ = slot
        members = []
        value = 0
        for priority, d, windows in rows:
            if day % 7 in windows:
                # Blend current benefit with the wait to replace this opportunity.
                value += priority * (9 + deferred.get((slot, d), 7))
                members.append(d)
        if members:
            ranked.append((-value, min(members), p, target, members))

    plan = []
    for _, _, p, target, members in sorted(ranked)[:slots]:
        for d in sorted(members + free.get((p, target), [])):
            plan.append(dict(deployment_id=d, ecosystem=p[0], package=p[1], version=target))
    return plan


def forecast(day, slots, groups):
    """Approximate next opportunities if all jobs wait. Use the known windows
    and today's capacity as an estimate, reserving 20% for new work.
    """
    pending = groups.copy()
    next_use = {}
    capacity = max(1, slots * 4 // 5)
    for delay in range(1, 8):
        weekday = (day + delay) % 7
        queue = []
        for slot, rows in pending.items():
            value = sum(priority for priority, _, windows in rows if weekday in windows)
            if value > 0:
                queue.append((-value, slot))
        for _, slot in sorted(queue)[:capacity]:
            rest = []
            for row in pending[slot]:
                _, d, windows = row
                if weekday in windows:
                    next_use[slot, d] = delay
                else:
                    rest.append(row)
            if rest:
                pending[slot] = rest
            else:
                del pending[slot]
    return next_use
