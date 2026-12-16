"""Stage 2 patch decisions from the current scan, feed and maintenance windows."""
import os
from bisect import bisect_left, bisect_right
from collections import defaultdict

from versions import version_key


def fix_by(opened_day, severity):
    return opened_day + (7 if severity >= 90 else 30 if severity >= 70 else
                         90 if severity >= 40 else 180)


def weight(day, criticality, advisory, opened_day):
    severity = advisory["severity"]
    flagged = advisory["exploited_day"]
    exploit = 10 if flagged is not None and flagged <= day else 1
    overdue = 5 if day > fix_by(opened_day, severity) else 1
    return criticality * severity * exploit * overdue


def _package(row):
    return row.get("ecosystem", "plain"), row["package"]


def _upgrade(did, package, target):
    return {"deployment_id": did, "ecosystem": package[0],
            "package": package[1], "version": target}


class Targets:
    """One bit per non-yanked release, least significant is oldest.

    Distinct releases have distinct order keys. Never look up a scan by
    spelling or assume the installed release is still available.
    """

    def __init__(self, package, rows, feed):
        self.ecosystem = package[0]
        self.rows = rows
        self.versions = [version_key(self.ecosystem, v) for v in rows]
        self.all = (1 << len(rows)) - 1
        self.closes = {}
        self.safe = self.all
        for aid, adv in feed:
            affected = 0
            for r in adv["ranges"]:
                low, high = r["introduced"], r["fixed"]
                left = self.bound(low) if low is not None else 0
                right = self.bound(high) if high is not None else len(rows)
                affected |= (1 << right) - (1 << left)
            self.closes[aid] = self.all ^ affected
            self.safe &= self.closes[aid]

    def bound(self, v):
        return bisect_left(self.versions, version_key(self.ecosystem, v))

    def newer(self, running):
        start = bisect_right(self.versions, version_key(self.ecosystem, running))
        return self.all & (-1 << start)

    def text(self, bit):
        return self.rows[bit.bit_length() - 1]


def reference(day, slots, deployments, advisories, releases, opened):
    """Walk all §14 exposures, including zero-extra-cost moves at capacity."""
    feed = defaultdict(list)
    for aid, adv in advisories.items():
        feed[_package(adv)].append((aid, adv))
    targets = {}
    newer = {}
    for did, dep in deployments.items():
        if day % 7 not in dep["windows"]:
            continue
        for installed in dep["packages"]:
            package = _package(installed)
            if package not in targets:
                targets[package] = Targets(package, releases.get(package, ()), feed[package])
            newer[did, package] = targets[package].newer(installed["version"])

    ranked = []
    for (did, aid), start in opened.items():
        adv = advisories[aid]
        package = _package(adv)
        available = newer.get((did, package), 0)
        if available and available & targets[package].closes[aid]:
            risk = weight(day, deployments[did]["criticality"], adv, start)
            ranked.append((-risk, did, aid))

    paid = defaultdict(int)
    upgrades = []
    for _, did, aid in sorted(ranked):
        package = _package(advisories[aid])
        options = newer.get((did, package), 0)
        if not options:
            continue
        book = targets[package]
        options &= book.closes[aid]
        if not slots:
            options &= paid[package]
        if not options:
            continue
        first = options & -options
        if not (first & paid[package]):
            slots -= 1
            if package[0] != "plain":
                paid[package] |= first
        upgrades.append(_upgrade(did, package, book.text(first)))
        del newer[did, package]
    return upgrades


def _by_risk(book, day, advisories):
    """Prefer lower base risk, breaking ties toward newer releases."""
    # Sweep the transitions of the affected intervals. Overlapping ranges
    # of a single advisory have already been merged by bitwise union.
    delta = [0] * (len(book.rows) + 1)
    for aid, closes in book.closes.items():
        risk = weight(day, 1, advisories[aid], day)
        affected = book.all ^ closes
        transitions = affected ^ (affected << 1)
        while transitions:
            bit = transitions & -transitions
            delta[bit.bit_length() - 1] += risk if affected & bit else -risk
            transitions ^= bit
    cost = 0
    costs = []
    for index in range(len(book.rows)):
        cost += delta[index]
        costs.append((cost, 1 << index))
    return sorted(costs, key=lambda row: (row[0], -row[1]))


def tuned(day, slots, deployments, advisories, releases, opened):
    """Aggregate avoided exposure weight over all upgrades sharing a slot."""
    fleet = defaultdict(list)
    for did, dep in deployments.items():
        if day % 7 in dep["windows"]:
            gap = min((w - day) % 7 or 7 for w in dep["windows"])
            for installed in dep["packages"]:
                fleet[_package(installed)].append((did, installed["version"], gap))
    feed, held = defaultdict(list), defaultdict(list)
    for aid, adv in advisories.items():
        feed[_package(adv)].append((aid, adv))
    for (did, aid), start in opened.items():
        held[did, _package(advisories[aid])].append((aid, start))

    groups = defaultdict(list)
    score = defaultdict(int)
    preventive = defaultdict(int)
    for package, users in fleet.items():
        book = Targets(package, releases.get(package, ()), feed[package])
        ordered = None
        for did, running, gap in users:
            newer = book.newer(running)
            if not newer:
                continue
            exposures = held.get((did, package))
            safe = newer & book.safe
            if safe:
                bit, cost = 1 << (safe.bit_length() - 1), 0
            elif exposures:
                # No fully safe release. Require at least one closure and
                # debit newly introduced exposures when comparing benefits.
                closes = 0
                for aid, _ in exposures:
                    closes |= book.closes[aid]
                options = closes & newer
                if not options:
                    continue
                if ordered is None:
                    ordered = _by_risk(book, day, advisories)
                cost, bit = next(row for row in ordered if options & row[1])
            else:
                continue

            target = book.text(bit)
            group = (package, target, did if package[0] == "plain" else "")
            groups[group].append(_upgrade(did, package, target))
            criticality = deployments[did]["criticality"]
            if exposures:
                saved = -cost
                for aid, start in exposures:
                    # Retained exposures keep their old due date and have
                    # no net benefit. Cancel their included base cost.
                    since = start if bit & book.closes[aid] else day
                    saved += weight(day, 1, advisories[aid], since)
                score[group] += saved * criticality * (gap + 1)
            else:
                distance = (newer & (2 * bit - 1)).bit_count()
                preventive[group] += criticality * gap * distance

    def rank(group):
        # Use spare slots only for moves between unaffected versions.
        return (group not in score, -score.get(group, 0), -preventive.get(group, 0), group)

    return [upgrade for group in sorted(groups, key=rank)[:slots] for upgrade in groups[group]]


def choose(day, slots, deployments, advisories, releases, opened):
    """The caller filters out frozen deployments and yanked release targets."""
    if not slots:
        return []
    policy = {"reference": reference, "tuned": tuned}[os.getenv("EXPOSURE_POLICY", "tuned")]
    return policy(day, slots, deployments, advisories, releases, opened)
