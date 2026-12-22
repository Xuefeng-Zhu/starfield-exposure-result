from bisect import bisect_left, bisect_right
from collections import Counter
from fractions import Fraction
import heapq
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
        if advisory.get("withdrawn_day") is not None:
            continue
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


class Planner:
    """Represent versions by increasing release index in each ecosystem/package."""

    def __init__(self, state, table, slots):
        self.table = table
        self.left = slots
        self.paid = {}
        self.plan = []
        self.edges = {}
        cuts = {}
        for (p, v), requirements in state["requires"].items():
            if not requirements:
                continue
            i = bisect_left(table[p][1], number(p[0], v))
            needs = self.edges[p, i] = {}
            for req in requirements:
                q = p[0], req["package"]
                r = req["range"]
                keys = table[q][1] if q in table else ()
                lo, hi = r["introduced"], r["fixed"]
                start = 0 if lo is None else bisect_left(keys, number(p[0], lo))
                end = len(keys) if hi is None else bisect_left(keys, number(p[0], hi))
                cuts.setdefault(q, set()).update((start, end))
                needs[q] = (1 << end) - (1 << start)
        # Equivalent releases impose identical requirements and are accepted
        # by the same client releases. Keep the requested preference order,
        # skipping equivalent alternatives after a failed branch.
        self.equivalent = {}
        for p, (names, _, _, _) in table.items():
            boundaries = sorted(cuts.get(p, ()))
            groups = {}
            for i in range(len(names)):
                requirements = self.edges.get((p, i), {})
                key = (bisect_right(boundaries, i), tuple(sorted(requirements.items())))
                groups.setdefault(key, []).append(i)
            for ids in groups.values():
                if len(ids) > 1:
                    mask = sum(1 << i for i in ids)
                    for i in ids:
                        self.equivalent[p, i] = mask
        self.base = {}
        self.incoming = {}
        self.fixed = {}
        self.compatible = {}

    def scan(self, d, packages):
        base = self.base[d] = {}
        incoming = self.incoming[d] = {}
        self.fixed[d] = {}
        for p, v in packages.items():
            i = base[p] = bisect_left(self.table[p][1], number(p[0], v))
            for q, allowed in self.edges.get((p, i), {}).items():
                incoming.setdefault(q, []).append((p, allowed))

    def clients(self, p, q, i):
        """Possible releases of p when q moves to i, including dropped requirements."""
        key = p, q, i
        if key not in self.compatible:
            bit = 1 << i
            self.compatible[key] = sum(1 << j for j in range(len(self.table[p][0]))
                                       if self.edges.get((p, j), {}).get(q, -1) & bit)
        return self.compatible[key]

    def search(self, d, root, targets, single=False):
        """Search forced repairs, stopping at the first legal completion."""
        fixed, base = self.fixed[d], self.base[d]
        if root in fixed:
            return ()
        incoming = self.incoming[d]
        limit = 1 if single else len(base)

        def extend(chosen, pending, budget):
            if len(chosen) + len(pending) > limit:
                return
            if not pending:
                return tuple(sorted(chosen.items()))
            if sum(not (options & self.paid.get(p, 0)) for p, options in pending.items()) > budget:
                return
            p = min(pending, key=lambda k: pending[k].bit_count())
            options = pending[p] & self.table[p][2] & (-2 << base[p])
            for moves in (fixed, chosen):
                for q, j in moves.items():
                    options &= self.edges.get((q, j), {}).get(p, -1)
            if not budget:
                options &= self.paid.get(p, 0)
            while options:
                bit = 1 << (options.bit_length() - 1)
                options ^= bit
                i = bit.bit_length() - 1
                identical = self.equivalent.get((p, i), 0)
                paid = self.paid.get(p, 0)
                if not (paid & bit):
                    identical &= ~paid
                options &= ~identical
                rest = pending.copy()
                del rest[p]
                for q, allowed in self.edges.get((p, i), {}).items():
                    if q not in base:
                        break
                    if q in chosen or q in fixed:
                        if not allowed & (1 << chosen.get(q, fixed.get(q))):
                            break
                    elif q in rest or not allowed & (1 << base[q]):
                        rest[q] = rest.get(q, -1) & allowed
                else:
                    # A scanned client must change if it rejects the new dependency.
                    # Already moved clients restricted options above.
                    for q, allowed in incoming.get(p, ()):
                        if q not in chosen and q not in fixed and not bit & allowed:
                            rest[q] = rest.get(q, -1) & self.clients(q, p, i)
                    if len(chosen) + 1 + len(rest) > limit:
                        continue
                    chosen[p] = i
                    answer = extend(chosen, rest, budget - int(not self.paid.get(p, 0) & bit))
                    del chosen[p]
                    if answer:
                        return answer
        return extend({}, {root: targets}, self.left) or ()

    def commit(self, d, moves):
        for p, i in moves:
            bit = 1 << i
            if not self.paid.get(p, 0) & bit:
                self.left -= 1
                if p[0] != "plain":
                    self.paid[p] = self.paid.get(p, 0) | bit
            self.fixed[d][p] = i
            self.plan.append(upgrade(d, p, self.table[p][0][i]))

    def valid(self, d, moves):
        changed = dict(self.fixed[d])
        changed.update(moves)
        final = {**self.base[d], **changed}
        for p, i in final.items():
            for q, allowed in self.edges.get((p, i), {}).items():
                if (p in changed or q in changed) and (q not in final or not (allowed >> final[q]) & 1):
                    return False
        return True


def evidence(state, day):
    """Estimate readiness and prior progress separately from the reported inventory."""
    histories = {}
    for seq, arrived, event, d, packages in state["scans"]:
        histories.setdefault(d, []).append((event, seq, packages))
    for rows in histories.values():
        rows.sort(key=lambda r: r[:2])

    # One vote per deployment per plan. Only arrived observations dated
    # after the attempt (or accepted later the same day) can resolve it.
    team_days = {}
    unknown = []
    for seq, when, upgrades in state["plans"]:
        if when >= day:
            continue
        batches = {}
        for u in upgrades:
            batches.setdefault(u["deployment_id"], []).append(u)
        for d, batch in batches.items():
            team = state["deployments"][d]["team_id"]
            counts = team_days.setdefault(team, {}).setdefault(when, [0, 0, 0])
            for event, order, packages in histories.get(d, ()):
                if event < when or order <= seq:
                    continue
                # A distant report could reflect more recent work.
                if event <= when + 1:
                    for u in batch:
                        p = u["ecosystem"], u["package"]
                        if p in packages and number(p[0], packages[p]) >= number(p[0], u["version"]):
                            counts[2] += 1
                            break
                    else:
                        counts[1] += 1
                else:
                    counts[0] += 1
                break
            else:
                counts[0] += 1
                if when >= day - 14:
                    unknown.append((team, when, d, batch))

    # A cluster of absent reports has a different interpretation from
    # silence on one deployment while its peers show progress.
    stalled = set()
    for team, days in team_days.items():
        for when, (missing, below, progressed) in days.items():
            if not progressed and (missing + below >= 2 or
                                   (below and days.get(when - 1, (0, 0, 0))[1])):
                stalled.add((team, when))
    pending = Counter()
    for team, when, d, batch in unknown:
        if (team, when) in stalled:
            # Two successful late reports can look like the beginning of
            # an outage. Restore priority on stronger or repeated evidence.
            missing, below, _ = team_days[team][when]
            if (missing + below >= 4 or (team, when - 1) in stalled or
                    (team, when + 1) in stalled):
                continue
        for u in batch:
            p = u["ecosystem"], u["package"]
            pending[d, p] += min(2, len(batch))

    # A team with fresh disruption evidence keeps a small positive
    # priority so unavoidable work is still tried.
    availability = {team: 20 for team, when in stalled if when == day - 1}
    return pending, availability


def choose(state, day, slots):
    """Rank the combined benefit of all deployments covered by each paid slot."""
    if not slots:
        return []
    table = catalog(state)
    pending, availability = evidence(state, day)
    installed = Counter(p for dep in state["deployments"].values() for p in dep["packages"])
    # When a different deployment can only join later, waiting can
    # consolidate work across windows. Forecast demand from known exposures.
    later = Counter()
    for d, aid in state["open"]:
        if (d, aid) in state["accepted_until"]:
            continue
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

    planner = Planner(state, table, slots)
    groups = {}
    closures = []
    spare = []
    for d, dep in state["deployments"].items():
        freezes = state["freezes"].get(d, ())
        windows = dep["windows"]
        if day % 7 not in windows or any(a <= day <= b for a, b in freezes):
            continue
        planner.scan(d, dep["packages"])
        gap = wait_days(day, windows, freezes)
        for p, pos in planner.base[d].items():
            names, ordered, allowed, masks = table[p]
            newer = allowed & (-2 << pos)
            if not newer:
                continue
            clean = newer
            fixes = 0
            weights = []
            for aid, mask in masks.items():
                if mask & (1 << pos):
                    if (d, aid) in state["accepted_until"]:
                        continue
                    fixes |= newer & ~mask
                    due = state["open"][d, aid]
                    adv = state["advisories"][aid]
                    late = min(14, max(0, day + 13 - due))
                    impact = adv["severity"] * (14 + 4 * late) * (10 + gap)
                    if adv["exploited_day"] is not None:
                        impact *= 10
                    else:
                        impact = impact * (1000 + 2 * adv["likelihood"]) // 1000
                    weights.append((mask, impact))
                else:
                    clean &= ~mask
            if fixes:
                closures.append((d, p, fixes))
                moves = ()
                for candidates in (clean & fixes, fixes & ~clean):
                    if candidates:
                        moves = planner.search(d, p, candidates)
                        if moves:
                            target = dict(moves)[p]
                            break
                if not moves:
                    continue
                benefit = sum(w for mask, w in weights if not (mask >> target) & 1)
                if any((mask >> target) & 1 for mask, _ in weights):
                    benefit //= 4
                value = dep["criticality"] * benefit
                retries = pending[d, p]
                readiness = availability.get(dep["team_id"], 100)
                if retries and readiness == 100:
                    value = value * (30 if retries == 1 else 4) // 100
                value = value * readiness // 100
                if gap == 1 and later[p, target]:
                    value = value * 800 // (later[p, target] + 800)
            elif clean:
                target = clean.bit_length() - 1
                moves = ((p, target),)
                value = 0
            else:
                continue
            group = (moves, d if p[0] == "plain" else "")
            prevention = dep["criticality"] * installed[p] * gap * (target - pos)
            groups.setdefault(group, {}).setdefault(d, []).append((bool(fixes), value, prevention))

    # Reprice every intersecting group whenever a nonplain slot is funded.
    # The heap retains stale entries, which are discarded by their prior cost.
    ranking = []
    linked = {}
    costs = {}
    for group, members in groups.items():
        moves, owner = group
        benefit = sum(v for rows in members.values() for required, v, _ in rows)
        prevention = sum(w for rows in members.values() for _, _, w in rows)
        required = any(f for rows in members.values() for f, _, _ in rows)
        if required:
            costs[group] = len(moves)
            ranking.append((-Fraction(benefit, len(moves)), -prevention, group, len(moves)))
            if not owner:
                for move in moves:
                    linked.setdefault(move, []).append((group, benefit, prevention))
        else:
            spare.append((-prevention, group))

    heapq.heapify(ranking)
    while ranking:
        _, _, group, cost = heapq.heappop(ranking)
        moves, owner = group
        if cost != costs.get(group) or cost > planner.left:
            continue
        del costs[group]
        for d in sorted(groups[group]):
            changed = planner.fixed[d]
            if any(p in changed and i != changed[p] for p, i in moves):
                continue
            extra = tuple((p, i) for p, i in moves if p not in changed)
            if not extra or not planner.valid(d, extra):
                continue
            if not owner:
                for p, i in extra:
                    if not planner.paid.get(p, 0) & (1 << i):
                        for neighbor, value, prevention in linked.get((p, i), ()):
                            if neighbor in costs:
                                costs[neighbor] -= 1
                                now = costs[neighbor]
                                heapq.heappush(ranking, (-Fraction(value, max(1, now)), -prevention, neighbor, now))
            planner.commit(d, extra)

    # Completing other packages cannot make an unaffordable extension affordable:
    # its union with those additions would have fit before them as well.
    for d, p, fixes in closures:
        if p not in planner.fixed[d]:
            moves = planner.search(d, p, fixes)
            if moves:
                planner.commit(d, moves)

    for _, group in sorted(spare):
        ((p, i),), owner = group
        if planner.left or planner.paid.get(p, 0) & (1 << i):
            for d in sorted(groups[group]):
                moves = planner.search(d, p, 1 << i, single=True)
                if moves:
                    planner.commit(d, moves)
    return planner.plan
