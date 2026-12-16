"""Stage 1 patch decisions from the current scan, feed and maintenance windows."""
import os
from bisect import bisect_left
from collections import defaultdict


def fix_by(opened_day, severity):
    return opened_day + (7 if severity >= 90 else 30 if severity >= 70 else
                         90 if severity >= 40 else 180)


def weight(day, criticality, advisory, opened_day):
    severity = advisory["severity"]
    flagged = advisory["exploited_day"]
    exploit = 10 if flagged is not None and flagged <= day else 1
    overdue = 5 if day > fix_by(opened_day, severity) else 1
    return criticality * severity * exploit * overdue


def _version(value):
    return tuple(map(int, value.split(".")))


def _intervals(versions, ranges):
    """Union of affected half-open intervals in a sorted list of releases."""
    spans = []
    for r in ranges:
        low, high = r["introduced"], r["fixed"]
        left = bisect_left(versions, _version(low)) if low else 0
        right = bisect_left(versions, _version(high)) if high else len(versions)
        if left < right:
            spans.append((left, right))
    merged = []
    for left, right in sorted(spans):
        if merged and left <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(right, merged[-1][1]))
        else:
            merged.append((left, right))
    return merged


def reference(day, slots, deployments, advisories, releases, opened):
    """§14. Only the highest-ranked fixable advisory for each pair can win."""
    running = {(did, p["package"]): p["version"]
               for did, dep in deployments.items() if day % 7 in dep["windows"]
               for p in dep["packages"]}
    versions = {pkg: [_version(v) for v in rows] for pkg, rows in releases.items()}
    positions = {pkg: {v: i for i, v in enumerate(rows)}
                 for pkg, rows in releases.items()}
    spans = {}
    best = {}
    for (did, aid), start in opened.items():
        adv = advisories[aid]
        package = adv["package"]
        pair = (did, package)
        if pair not in running:
            continue
        if aid not in spans:
            spans[aid] = _intervals(versions[package], adv["ranges"])
        current = positions[package][running[pair]]
        # The first release outside the entire connected affected interval.
        for left, right in spans[aid]:
            if left <= current < right:
                if right < len(versions[package]):
                    risk = weight(day, deployments[did]["criticality"], adv, start)
                    row = (-risk, did, aid, package, releases[package][right])
                    if pair not in best or row < best[pair]:
                        best[pair] = row
                break
    return [{"deployment_id": did, "package": package, "version": target}
            for _, did, _, package, target in sorted(best.values())[:slots]]


def _targets(day, rows, advisories, installed):
    """Choose the lowest base-risk closing release, preferring newer ties.

    A bit denotes one advisory. Sweep the endpoints once to avoid checking
    every range on every target for every deployment.
    """
    versions = [_version(v) for v in rows]
    toggle = [0] * (len(rows) + 1)
    delta = [0] * (len(rows) + 1)
    bits = {}
    for i, (aid, adv) in enumerate(advisories):
        bits[aid] = bit = 1 << i
        risk = weight(day, 1, adv, day)
        for left, right in _intervals(versions, adv["ranges"]):
            toggle[left] ^= bit
            toggle[right] ^= bit
            delta[left] += risk
            delta[right] -= risk

    coverage, risk = [], []
    active = cost = 0
    for i in range(len(rows)):
        active ^= toggle[i]
        cost += delta[i]
        coverage.append(active)
        risk.append(cost)

    by_risk = sorted(range(len(rows)), key=lambda i: (risk[i], -i))
    choices = {}
    for i, current in enumerate(rows):
        if current not in installed:
            continue
        for j in by_risk:
            if j <= i:
                continue
            if coverage[i] & ~coverage[j] or (not coverage[i] and not coverage[j]):
                choices[current] = (rows[j], coverage[j], risk[j], j - i)
                break
    return choices, bits


def tuned(day, slots, deployments, advisories, releases, opened):
    """Rank by risk removed and the cost of waiting for the next window."""
    fleet = defaultdict(list)
    for did, dep in deployments.items():
        if day % 7 in dep["windows"]:
            gap = min((w - day) % 7 or 7 for w in dep["windows"])
            for row in dep["packages"]:
                fleet[row["package"]].append((did, row["version"], gap))

    feed = defaultdict(list)
    for aid, adv in advisories.items():
        feed[adv["package"]].append((aid, adv))
    held = defaultdict(list)
    for (did, aid), start in opened.items():
        held[did, advisories[aid]["package"]].append((aid, start))

    ranked = []
    for package, users in fleet.items():
        choices, bits = _targets(day, releases[package], feed[package],
                                 {current for _, current, _ in users})
        for did, current, gap in users:
            if current not in choices:
                continue
            target, remaining, cost, distance = choices[current]
            criticality = deployments[did]["criticality"]
            exposures = held.get((did, package))
            if exposures:
                # Charge for newly introduced exposures. A retained exposure
                # keeps its old due date and contributes no reduction.
                saved = -cost
                for aid, start in exposures:
                    adv = advisories[aid]
                    if remaining & bits[aid]:
                        saved += weight(day, 1, adv, day)
                    else:
                        saved += weight(day, 1, adv, start)
                priority = (0, -saved * criticality * (gap + 1))
            else:
                # Only use spare capacity for safe preventive updates.
                priority = (1, -criticality * distance * gap)
            ranked.append((priority, did, package, target))
    return [{"deployment_id": did, "package": package, "version": target}
            for _, did, package, target in sorted(ranked)[:slots]]


def choose(day, slots, deployments, advisories, releases, opened):
    if not slots:
        return []
    policy = {"reference": reference, "tuned": tuned}[os.getenv("EXPOSURE_POLICY", "tuned")]
    return policy(day, slots, deployments, advisories, releases, opened)
