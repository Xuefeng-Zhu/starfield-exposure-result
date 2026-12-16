"""Stage 3 patch decisions from the current scan, feed and maintenance windows."""
import heapq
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


def _bits(mask, newest=False):
    while mask:
        bit = 1 << (mask.bit_length() - 1) if newest else mask & -mask
        yield bit
        mask ^= bit


def _holds(version, low, high):
    return (version is not None and (low is None or low <= version)
            and (high is None or version < high))


class Plan:
    """An upgrade being considered is a package and a single target bit."""

    def __init__(self, day, slots, deployments, advisories, releases, opened, requirements):
        self.slots = slots
        self.upgrades = []
        self.paid = defaultdict(int)
        self.rules = {}
        self.books = {}
        self.current = {}
        self.newer = {}
        self.moved = defaultdict(set)
        self.ranked = []

        feed = defaultdict(list)
        for aid, adv in advisories.items():
            feed[_package(adv)].append((aid, adv))
        for (eco, name, version), rules in requirements.items():
            if not rules:
                continue
            compiled = []
            for rule in rules:
                r = rule["range"]
                low, high = r["introduced"], r["fixed"]
                compiled.append(((eco, rule["package"]),
                                 version_key(eco, low) if low is not None else None,
                                 version_key(eco, high) if high is not None else None))
            self.rules[(eco, name), version] = compiled

        for did, dep in deployments.items():
            if day % 7 not in dep["windows"]:
                continue
            self.current[did] = {}
            for row in dep["packages"]:
                p = _package(row)
                if p not in self.books:
                    self.books[p] = Targets(p, releases.get(p, ()), feed[p])
                self.current[did][p] = version_key(p[0], row["version"])
                self.newer[did, p] = self.books[p].newer(row["version"])

        self.possible = self.newer.copy()
        if self.rules:
            self.prune()

        for (did, aid), start in opened.items():
            adv = advisories[aid]
            p = _package(adv)
            available = self.newer.get((did, p), 0)
            if available and available & self.books[p].closes[aid]:
                risk = weight(day, deployments[did]["criticality"], adv, start)
                self.ranked.append((-risk, did, aid, p))
        self.ranked.sort()
        self.by_deployment = defaultdict(list)
        for row in self.ranked:
            self.by_deployment[row[1]].append(row)

    def prune(self):
        """Remove impossible targets in bulk before trying any assignments.

        If a target requires an absent package, or no possible version of
        its dependency lies inside the range, no joint upgrade can use it.
        Group releases with the same constraint to test the range once.
        """
        constraints = defaultdict(dict)
        for p, book in self.books.items():
            for i, version in enumerate(book.versions):
                for rule in self.rules.get((p, version), ()):
                    masks = constraints[p]
                    masks[rule] = masks.get(rule, 0) | (1 << i)
        for (did, p), candidates in self.possible.items():
            current = self.current[did]
            for (dep, low, high), mask in constraints.get(p, {}).items():
                if not candidates & mask or _holds(current.get(dep), low, high):
                    continue
                if dep in current:
                    rows = self.books[dep].versions
                    left = bisect_left(rows, low) if low is not None else 0
                    right = bisect_left(rows, high) if high is not None else len(rows)
                    if self.possible[did, dep] & ((1 << right) - (1 << left)):
                        continue
                candidates &= ~mask
            self.possible[did, p] = candidates

        # An immovable installed client constrains every upgrade of its
        # dependency. A violation elsewhere in the old scan is irrelevant.
        for (did, client), options in self.possible.items():
            if options:
                continue
            version = self.current[did][client]
            for dep, low, high in self.rules.get((client, version), ()):
                if (did, dep) in self.possible:
                    rows = self.books[dep].versions
                    left = bisect_left(rows, low) if low is not None else 0
                    right = bisect_left(rows, high) if high is not None else len(rows)
                    self.possible[did, dep] &= (1 << right) - (1 << left)

    def key(self, p, bit):
        return self.books[p].versions[bit.bit_length() - 1]

    def add(self, did, moves):
        for p, bit in moves.items():
            if not self.paid[p] & bit:
                self.slots -= 1
                if p[0] != "plain":
                    self.paid[p] |= bit
            self.current[did][p] = self.key(p, bit)
            self.moved[did].add(p)
            del self.newer[did, p]
            self.upgrades.append(_upgrade(did, p, self.books[p].text(bit)))

    def forced(self, did, selected):
        """Return necessary remaining moves, or None if this branch is impossible.

        Each broken requirement touching an upgrade has a fixed endpoint.
        A fixed client forces the dependency into its range. A fixed dependency
        forces the client to change. Two fixed endpoints cannot be repaired.
        """
        if not self.rules:
            return {}
        after = self.current[did].copy()
        for p, bit in selected.items():
            after[p] = self.key(p, bit)
        fixed = self.moved[did].union(selected)
        needed = {}
        for client, version in after.items():
            for dep, low, high in self.rules.get((client, version), ()):
                if client not in fixed and dep not in fixed:
                    continue
                if _holds(after.get(dep), low, high):
                    continue
                if client in fixed:
                    if dep in fixed or dep not in after:
                        return None
                    p = dep
                    rows = self.books[p].versions
                    left = bisect_left(rows, low) if low is not None else 0
                    right = bisect_left(rows, high) if high is not None else len(rows)
                    options = ((1 << right) - (1 << left)) & self.possible[did, p]
                else:
                    p = client
                    options = self.possible[did, p]
                needed[p] = needed.get(p, options) & options
                if not needed[p]:
                    return None
        return needed

    def solve(self, did, root, options, *, single=False, newest=False):
        """Minimize number of added upgrades, charging only new slots.

        Each branch fixes one more installed package. Trying all releases
        of a mandatory move is complete, including on a dependency cycle.
        """
        if (did, root) not in self.newer:
            return None
        options &= self.possible[did, root]
        if not self.slots:
            options &= self.paid[root]
        if not options:
            return None
        best = None
        limit = 2 if single else len(self.current[did]) + 1

        def visit(selected, budget):
            nonlocal best, limit
            needed = self.forced(did, selected)
            if needed is None or len(selected) + len(needed) >= limit:
                return
            if not needed:
                best = selected
                limit = len(selected)
                return
            # Every distinct package in this deployment needs its own slot
            # unless the identical target has already been paid for.
            minimum = sum(not (mask & self.paid[p]) for p, mask in needed.items())
            if minimum > budget:
                return
            p = min(needed, key=lambda key: needed[key].bit_count())
            choices = needed[p] if budget else needed[p] & self.paid[p]
            for bit in _bits(choices, newest):
                if len(selected) + len(needed) >= limit:
                    break
                visit({**selected, p: bit}, budget - int(not (bit & self.paid[p])))

        for bit in _bits(options, newest):
            visit({root: bit}, self.slots - int(not (bit & self.paid[root])))
            if limit == 1:
                break
        return best

    def singles(self, rows):
        """Repeat full ranked walks. Only changed deployments need a retry.

        Elsewhere an infeasible move stays infeasible: adding to the plan
        cannot decrease the cost of the union with any proposed set.
        """
        pending = defaultdict(list)
        while rows:
            changed = set()
            tried = {}
            for row in rows:
                _, did, aid, p = row
                pair = (did, p)
                if pair not in self.newer:
                    continue
                # A higher-ranked advisory may have tried these exact
                # versions already, before any change on this deployment.
                seen = tried.get(pair)
                generation = len(self.moved[did])
                failed = seen[1] if seen and seen[0] == generation else 0
                options = self.books[p].closes[aid] & self.newer[pair] & ~failed
                if not options:
                    continue
                moves = self.solve(did, p, options, single=True)
                if moves:
                    self.add(did, moves)
                    changed.add(did)
                else:
                    tried[pair] = generation, failed | options
                    pending[did].append(row)
            for did in changed:
                pending.pop(did, None)
            rows = sorted(row for d in changed for row in self.by_deployment[d])
        return pending

    def complete(self):
        # Merge the ranked lists lazily, reconsidering all exposures on a
        # deployment after a joint move changes its local constraints.
        pending = self.singles(self.ranked)
        queue = [(rows[0], 0) for rows in pending.values()]
        heapq.heapify(queue)
        while queue:
            (_, did, aid, p), index = heapq.heappop(queue)
            moves = self.solve(did, p, self.books[p].closes[aid])
            if moves:
                self.add(did, moves)
                pending[did] = self.singles(self.by_deployment[did])[did]
                index = 0
            else:
                index += 1
            if index < len(pending[did]):
                heapq.heappush(queue, (pending[did][index], index))
        return self.upgrades


def reference(day, slots, deployments, advisories, releases, opened, requirements):
    return Plan(day, slots, deployments, advisories, releases, opened, requirements).complete()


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


def tuned(day, slots, deployments, advisories, releases, opened, requirements):
    """Prioritize shared reductions, solving dependencies before adding a group."""
    plan = Plan(day, slots, deployments, advisories, releases, opened, requirements)
    held = defaultdict(list)
    for (did, aid), start in opened.items():
        held[did, _package(advisories[aid])].append((aid, start))

    ordered = {}
    groups = defaultdict(list)
    score = defaultdict(int)
    preventive = defaultdict(int)
    for (did, p), newer in plan.newer.items():
        if not newer:
            continue
        book = plan.books[p]
        exposures = held.get((did, p))
        safe = newer & book.safe
        if safe:
            bit, cost = 1 << (safe.bit_length() - 1), 0
        elif exposures:
            closes = 0
            for aid, _ in exposures:
                closes |= book.closes[aid]
            options = closes & newer
            if not options:
                continue
            if p not in ordered:
                ordered[p] = _by_risk(book, day, advisories)
            cost, bit = next(row for row in ordered[p] if options & row[1])
        else:
            continue

        group = (p, bit, did if p[0] == "plain" else "")
        groups[group].append(did)
        dep = deployments[did]
        gap = min((w - day) % 7 or 7 for w in dep["windows"])
        if exposures:
            saved = -cost
            for aid, start in exposures:
                since = start if bit & book.closes[aid] else day
                saved += weight(day, 1, advisories[aid], since)
            score[group] += saved * dep["criticality"] * (gap + 1)
        else:
            distance = (newer & (2 * bit - 1)).bit_count()
            preventive[group] += dep["criticality"] * gap * distance

    def rank(group):
        return (group not in score, -score.get(group, 0), -preventive.get(group, 0), group)

    # Try each preferred version with its minimum support set. Resolve
    # remaining exposures before spending spare capacity on safe refreshes.
    for group in sorted(score, key=rank):
        p, bit, _ = group
        for did in groups[group]:
            moves = plan.solve(did, p, bit, newest=True)
            if moves:
                plan.add(did, moves)
    plan.complete()
    count = len(plan.upgrades)
    for group in sorted(preventive, key=rank):
        p, bit, _ = group
        for did in groups[group]:
            if (did, p) in held:
                continue
            moves = plan.solve(did, p, bit, single=True)
            if moves:
                plan.add(did, moves)
    # An update of a client can enable another upgrade of its dependency.
    return plan.complete() if len(plan.upgrades) > count else plan.upgrades


def choose(day, slots, deployments, advisories, releases, opened, requirements):
    """The caller filters out frozen deployments and yanked release targets."""
    if not slots:
        return []
    policy = {"reference": reference, "tuned": tuned}[os.getenv("EXPOSURE_POLICY", "tuned")]
    return policy(day, slots, deployments, advisories, releases, opened, requirements)
