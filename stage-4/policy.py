"""Plan compatible upgrades using only current scans and published records."""
from bisect import bisect_left
from collections import defaultdict
from heapq import heappop, heappush
from itertools import accumulate

from versions import key


def span(numbers, eco, r):
    lo = bisect_left(numbers, key(eco, r['introduced'])) if r['introduced'] else 0
    hi = bisect_left(numbers, key(eco, r['fixed'])) if r['fixed'] else len(numbers)
    return (1 << hi) - (1 << lo)


def bits(mask):
    while mask:
        bit = mask & -mask
        yield bit
        mask ^= bit


class Plan:
    """One bit per released version, in ascending ecosystem order."""
    def __init__(self, day, slots, deployments, releases, advisories, exposures,
                 yanked, frozen, requires, accepted):
        self.left = slots
        self.cache = {}
        # Speculative pricing can try many incompatible sets. Bound those
        # searches, reserving complete feasibility checks for the final pass.
        self.pricing = True
        self.paid = defaultdict(int)
        self.plan = []
        self.texts = releases
        self.index = {}
        self.available = {}
        self.edges = defaultdict(dict)
        self.parents = defaultdict(set)
        self.accept = {}
        self.singles = {}
        numbers = {}
        for p, texts in releases.items():
            order = numbers[p] = [key(p[0], v) for v in texts]
            self.index[p] = {v: 1 << i for i, v in enumerate(order)}
            self.available[p] = sum(1 << i for i, v in enumerate(texts) if (*p, v) not in yanked)
        for (eco, name, v), reqs in requires.items():
            if not reqs:
                continue
            p = (eco, name)
            x = self.index[p][key(eco, v)]
            for req in reqs:
                q = eco, req['package']
                self.edges[p, x][q] = span(numbers.get(q, ()), eco, req['range'])
                self.parents[q].add(p)

        self.parents = {p: sorted(qs) for p, qs in self.parents.items()}
        self.equivalent = {}
        # Incoming requirements have interval domains. A change in a
        # parent's acceptance mask cuts the release order into classes.
        cuts = defaultdict(int)
        for links in self.edges.values():
            for q, allowed in links.items():
                cuts[q] |= allowed ^ (allowed << 1)
        for p in releases:
            if p not in self.parents and not any((p, v) in self.edges
                                                 for v in self.index[p].values()):
                continue
            choices = {}
            for x in self.index[p].values():
                if cuts[p] & x:
                    choices = {}
                signature = tuple(sorted(self.edges.get((p, x), {}).items()))
                choices[signature] = choices.get(signature, 0) | x
                self.equivalent[p, x] = choices[signature]
        self.current = {}
        self.moved = defaultdict(set)
        for d, dep in deployments.items():
            if d in frozen or day % 7 not in dep['windows']:
                continue
            state = self.current[d] = {}
            for r in dep['packages']:
                p = r['ecosystem'], r['package']
                state[p] = self.index[p][key(p[0], r['version'])]

        safe = {}
        for a, adv in advisories.items():
            p = package(adv)
            allowed = self.available.get(p, 0)
            for r in adv['ranges']:
                allowed &= ~span(numbers.get(p, ()), p[0], r)
            safe[a] = p, allowed

        # Rule 4 cares whether a target fixes any actionable exposure,
        # including one of zero severity. Merge target masks per job.
        self.fixes = defaultdict(int)
        for d, a in exposures:
            if d in self.current and (d, a) not in accepted:
                p, allowed = safe[a]
                mask = allowed & -(self.current[d][p] << 1)
                if mask:
                    self.fixes[d, p] |= mask

    def add(self, d, changes):
        for p, x in changes.items():
            if p[0] == 'plain':
                self.left -= 1
            elif not self.paid[p] & x:
                self.left -= 1
                self.paid[p] |= x
            self.current[d][p] = x
            self.moved[d].add(p)
            self.plan.append(dict(deployment_id=d, ecosystem=p[0], package=p[1],
                                  version=self.texts[p][x.bit_length() - 1]))
        self.singles.pop(d, None)

    def single(self, d, p, allowed):
        """All individual targets compatible with the current partial plan."""
        options = self.singles.setdefault(d, {})
        if p not in options:
            state = self.current[d]
            domain = self.available[p] & -(state[p] << 1)
            for q in self.parents.get(p, ()):
                if q in state:
                    domain &= self.edges.get((q, state[q]), {}).get(p, -1)
            if self.edges:
                for x in bits(domain):
                    for q, mask in self.edges.get((p, x), {}).items():
                        if not mask & state.get(q, 0):
                            domain ^= x
                            break
            options[p] = domain
        return options[p] & allowed & (-1 if self.left else self.paid[p])

    def supports(self, parent, child, x):
        """All newer parent choices that allow the proposed child release."""
        k = parent, child, x
        if k not in self.accept:
            self.accept[k] = sum(y for y in bits(self.available[parent])
                                 if self.edges.get((parent, y), {}).get(child, -1) & x)
        return self.accept[k]

    def solve(self, d, root, targets):
        state = self.current[d]
        fingerprint = tuple((q, x, self.paid[q], q in self.moved[d])
                            for q, x in state.items() if q[0] == root[0])
        k = root, targets, fingerprint, self.left
        if k not in self.cache:
            if len(self.cache) == 512:
                self.cache.clear()
            self.cache[k] = self.search(d, root, targets)
        return self.cache[k]

    def search(self, d, root, targets):
        """Extend a deployment by branching only on forced changes.

        A changed endpoint fixes its version. A neighbor that cannot keep
        its installed version must change too. Propagate these constraints
        from both directions, including when a previously absent edge appears.
        """
        state = self.current[d]
        fixed = self.moved[d]
        best = None
        attempts = 0
        if not self.left:
            targets &= self.paid[root]
        if not targets or root in fixed:
            return None

        def visit(todo, chosen, left):
            nonlocal best, attempts
            if not todo:
                best = chosen
                return
            if sum(not (dom & self.paid[q]) for q, dom in todo.items()) > left:
                return
            p = min(todo, key=lambda q: todo[q].bit_count())
            choices = todo.pop(p)
            if not left:
                choices &= self.paid[p]
            while choices:
                attempts += 1
                if self.pricing and attempts > 96:
                    return
                x = 1 << (choices.bit_length() - 1)
                choices ^= x
                if choices:
                    # Equal outgoing edges and identical incoming acceptance
                    # make lower choices redundant unless one costs less.
                    same = self.equivalent.get((p, x), 0)
                    if not self.paid[p] & x:
                        same &= ~self.paid[p]
                    choices &= ~same
                pending = todo.copy()
                possible = True
                for q, domain in self.edges.get((p, x), {}).items():
                    if q not in state:
                        possible = False
                        break
                    if q in fixed or q in chosen:
                        if not domain & chosen.get(q, state[q]):
                            possible = False
                            break
                    elif q in pending or not state[q] & domain:
                        pending[q] = pending.get(q, self.available[q] & -(state[q] << 1)) & domain
                        if not pending[q]:
                            possible = False
                            break
                if not possible:
                    continue
                for q in self.parents.get(p, ()):
                    if q not in state:
                        continue
                    valid = self.edges.get((q, chosen.get(q, state[q])), {}).get(p, -1) & x
                    if q in fixed or q in chosen:
                        if not valid:
                            possible = False
                            break
                    elif q in pending or not valid:
                        domain = pending.get(q, self.available[q] & -(state[q] << 1))
                        pending[q] = domain & self.supports(q, p, x)
                        if not pending[q]:
                            possible = False
                            break
                if possible:
                    visit(pending, {**chosen, p: x}, left - int(not (x & self.paid[p])))
                    if best:
                        return
        visit({root: targets}, {}, self.left)
        return best


def finish(ctx):
    """Try all remaining fixes, charging only new slots.

    Failure is monotone. Any later valid extension of this deployment
    would also have fitted now, including the intervening changes to it.
    Slots paid elsewhere in the meantime cost at least the credits gained.
    """
    ctx.pricing = False
    ctx.cache.clear()
    for (d, p), mask in sorted(ctx.fixes.items()):
        if p in ctx.moved[d]:
            continue
        change = ctx.solve(d, p, mask)
        if change:
            ctx.add(d, change)
            if not ctx.left:
                break
    return ctx.plan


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


def choose(day, slots, deployments, releases, advisories, exposures, yanked, frozen, requires, accepted):
    if not slots:
        return []
    # Keep the Stage 3 estimator and scheduling rule for actionable risk.
    # A paid dependency may still have accepted exposures.
    suppressed = {(d, package(advisories[a])) for d, a in accepted if a in advisories}
    if suppressed:
        for d, a in exposures:
            if (d, a) not in accepted:
                suppressed.discard((d, package(advisories[a])))
    catalog, info = index_feed(day, releases, advisories, yanked)
    extra = defaultdict(list)
    for (d, a), due in exposures.items():
        if (d, a) in accepted:
            # An accepted exposure contributes no benefit when closed.
            p, bit, weight = info[a]
            extra[d, p].append((bit, -weight))
        elif due < day + 6:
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
            if (d, p) in suppressed:
                continue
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
    ctx = Plan(day, slots, deployments, releases, advisories, exposures, yanked, frozen, requires, accepted)
    return schedule(ctx, groups, deferred, free)


def candidates(ctx, d, p, target):
    """One candidate per root, repairing both incoming and outgoing requirements."""
    if ctx.single(d, p, target):
        return {p: target}
    change = ctx.solve(d, p, target)
    if change is None:
        change = ctx.solve(d, p, ctx.fixes.get((d, p), 0) & ~target)
    return change


def charge(d, installation):
    return tuple(sorted((q, x, d if q[0] == 'plain' else None)
                        for q, x in installation.items()))


def schedule(ctx, groups, deferred, free):
    """Rank groups by benefit and the number of additional slots needed.

    Different deployments wanting the same package release can have
    different dependencies. Group only identical sets of chargeable
    targets. When a target is paid for, update each related priority
    and skip obsolete heap entries. Recheck legality before installation.
    """
    packages = defaultdict(dict)
    for slot, rows in groups.items():
        p, target, _ = slot
        x = ctx.index[p][key(p[0], target)]
        for priority, d, _ in rows:
            if d not in ctx.current:
                continue
            change = candidates(ctx, d, p, x)
            if change:
                cost = charge(d, change)
                # Multiple roots can discover the same installation. Count
                # each root's expected benefit once for that deployment.
                prior = packages[cost].get(d, (0,))[0]
                packages[cost][d] = prior + priority * (9 + deferred.get((slot, d), 7)), p, x

    queue = []
    remaining = {}
    consumers = defaultdict(list)
    totals = {}
    for cost, members in packages.items():
        total = totals[cost] = sum(v for v, _, _ in members.values())
        remaining[cost] = len(cost)
        for slot in cost:
            consumers[slot].append(cost)
        heappush(queue, (-total * 100 // (75 + 25 * len(cost)), cost, len(cost)))
    while queue:
        _, cost, size = heappop(queue)
        if size != remaining[cost]:
            continue
        remaining[cost] = -1
        for d, (_, p, x) in sorted(packages[cost].items()):
            if p in ctx.moved[d]:
                continue
            change = candidates(ctx, d, p, x)
            if not change:
                continue
            added = [(q, y, None) for q, y in change.items()
                     if q[0] != 'plain' and not ctx.paid[q] & y]
            ctx.add(d, change)
            for slot in added:
                for other in consumers[slot]:
                    if remaining[other] > 0:
                        left = remaining[other] - 1
                        remaining[other] = left
                        heappush(queue, (-totals[other] * 100 // (75 + 25 * left), other, left))
        for p, x, owner in cost:
            if owner is None and ctx.paid[p] & x:
                target = ctx.texts[p][x.bit_length() - 1]
                for d in free.pop((p, target), ()):
                    if p not in ctx.moved[d] and ctx.single(d, p, x):
                        ctx.add(d, {p: x})
    return finish(ctx) if ctx.left else ctx.plan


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
