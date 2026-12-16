"""Constraint search for simultaneous upgrades within one deployment."""
from bisect import bisect_left
from collections import defaultdict

from versions import version


def fits(order, span):
    lower, upper = span
    return (order is not None and (lower is None or lower <= order)
            and (upper is None or order < upper))


def broken(needs, running, moves):
    """A violated edge touching an upgrade forces its other endpoint to move."""
    for p, installed in running.items():
        n = moves.get(p, installed)
        deps = needs.get((p, n))
        if not deps:
            continue
        for dep, span in deps.items():
            if p not in moves and dep not in moves:
                continue
            if not fits(moves.get(dep, running.get(dep)), span):
                return dep if p in moves else p
    return None


class Constraints:
    def __init__(self, state):
        self.needs = state.needs
        self.versions = {p: sorted(v) for p, v in state.releases.items()}
        self.bits = {(p, n): 1 << i for p, orders in self.versions.items()
                     for i, n in enumerate(orders)}
        self.available = {p: ((1 << len(orders)) - 1) ^
                          sum(self.bits[p, n] for n in state.yanked.get(p, ()))
                          for p, orders in self.versions.items()}
        self.incoming = defaultdict(list)
        self.limits = {}
        for (p, n), dependencies in self.needs.items():
            for dep, span in dependencies.items():
                self.incoming[dep].append((p, self.bits[p, n], span))

    def allowed(self, p, n):
        """Masks of compatible versions for every neighbor, in both directions."""
        if (p, n) in self.limits:
            return self.limits[p, n]
        allowed = {}
        for q, (lower, upper) in self.needs.get((p, n), {}).items():
            orders = self.versions.get(q, ())
            start = 0 if lower is None else bisect_left(orders, lower)
            end = len(orders) if upper is None else bisect_left(orders, upper)
            allowed[q] = (1 << end) - (1 << start)
        for q, bit, span in self.incoming.get(p, ()):
            if not fits(n, span):
                allowed[q] = allowed.get(q, -1) & ~bit
        self.limits[p, n] = allowed
        return allowed

    def solve(self, running, fixed, package, choices, paid, budget):
        """Restrict domains only from upgraded endpoints. An unchanged pair
        can remain broken. If a current version is ruled out, we must branch
        on its replacements. Otherwise leaving it alone is a legal solution.
        """
        current = {p: self.bits[p, n] for p, n in running.items()}
        domains = {p: bit | (self.available[p] & -bit) for p, bit in current.items()}
        moves = fixed.copy()
        free = defaultdict(int)
        for p, n in paid:
            free[p] |= self.bits[p, n]

        def assign(allowed, p, n):
            allowed[p] = self.bits[p, n]
            for q, mask in self.allowed(p, n).items():
                if q not in allowed:
                    if q in self.needs.get((p, n), ()):
                        return False
                    continue
                allowed[q] &= mask
                if not allowed[q]:
                    return False
            return True

        # Pass the recursion target explicitly so each search releases its
        # captured domains immediately, without a cyclic garbage collection.
        def extend(recurse, allowed, remaining):
            least, minimum_cost = None, 0
            for p, mask in allowed.items():
                if mask & current[p] or p in moves:
                    continue
                if not mask & free[p]:
                    minimum_cost += 1
                    if minimum_cost > remaining:
                        return False
                if least is None or mask.bit_count() < least.bit_count():
                    variable, least = p, mask
            if least is None:
                return True
            if remaining == minimum_cost and least & free[variable]:
                least &= free[variable]
            seen = set()
            while least:
                i = least.bit_length() - 1
                bit = 1 << i
                least ^= bit
                price = int(not free[variable] & bit)
                n = self.versions[variable][i]
                trial = allowed.copy()
                if not assign(trial, variable, n):
                    continue
                # Equal remaining domains imply identical continuations.
                signature = price, tuple(m for q, m in trial.items() if q != variable)
                if signature in seen:
                    continue
                seen.add(signature)
                moves[variable] = n
                if recurse(recurse, trial, remaining - price):
                    return True
                del moves[variable]
            return False

        for p, n in fixed.items():
            assign(domains, p, n)
        for n in choices:
            if not self.bits[package, n] & domains[package]:
                continue
            price = int((package, n) not in paid)
            if price > budget:
                continue
            trial = domains.copy()
            if assign(trial, package, n):
                moves[package] = n
                if extend(extend, trial, budget - price):
                    return tuple(sorted((p, v) for p, v in moves.items() if p not in fixed))
        return ()


def group_score(members, cost):
    return sum(score for score, _ in members) * 1000 // cost


def compatible_plan(state, slots, nominations):
    constraints = Constraints(state)
    installed = {}
    signatures = {}
    proposals = defaultdict(list)
    candidates = []
    first = {}
    for score, d, package, choices in nominations:
        if d not in installed:
            installed[d] = {p: version(p[0], v) for p, v in state.inventory[d].items()}
            signatures[d] = frozenset(installed[d].items())
        running = installed[d]
        cache_key = signatures[d], package, choices
        if cache_key not in first:
            first[cache_key] = constraints.solve(running, {}, package, choices, set(), slots)
        bundle = first[cache_key]
        # A bundle initially too expensive may become affordable after
        # another deployment buys one or more of its targets.
        candidates.append((score, d, package, choices))
        if bundle:
            proposals[d if package[0] == "plain" else "", bundle].append((score, d))

    chosen = defaultdict(dict)
    paid = set()
    remaining = slots

    def commit(d, bundle):
        nonlocal remaining
        for p, n in bundle:
            if p[0] == "plain" or (p, n) not in paid:
                remaining -= 1
            if p[0] != "plain":
                paid.add((p, n))
            chosen[d][p] = n

    ranked = sorted(proposals, key=lambda k: (-group_score(proposals[k], len(k[1])), k))
    for key in ranked:
        bundle = key[1]
        for _, d in proposals[key]:
            fixed = chosen[d]
            if any(p in fixed and fixed[p] != n for p, n in bundle):
                continue
            extra = [(p, n) for p, n in bundle if p not in fixed]
            if not extra or sum((p, n) not in paid for p, n in extra) > remaining:
                continue
            if fixed and broken(state.needs, installed[d], fixed | dict(extra)):
                continue
            commit(d, extra)

    # Each successful pass assigns at least one previously unused pair.
    # Reconsider earlier failures as shared slot costs change.
    candidates.sort(key=lambda x: (-x[0], x[1], x[2]))
    while remaining:
        progress = False
        for _, d, p, choices in candidates:
            if p in chosen[d]:
                continue
            extra = constraints.solve(installed[d], chosen[d], p, choices, paid, remaining)
            if extra:
                commit(d, extra)
                progress = True
                if not remaining:
                    break
        if not progress:
            break
    return [dict(deployment_id=d, ecosystem=p[0], package=p[1], version=state.releases[p][n])
            for d in sorted(chosen) for p, n in sorted(chosen[d].items())]
