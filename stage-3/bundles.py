"""Constraint search for simultaneous upgrades within one deployment."""
from bisect import bisect_right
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
        self.available = {p: sorted(versions.keys() - state.yanked.get(p, ()), reverse=True)
                          for p, versions in state.releases.items()}
        # Equal outgoing requirements and identical positions relative to
        # every incoming bound are interchangeable for support upgrades.
        edges = defaultdict(set)
        for dependencies in self.needs.values():
            for dep, span in dependencies.items():
                edges[dep].update(n for n in span if n is not None)
        self.classes = {}
        for p, orders in self.available.items():
            bounds = sorted(edges[p])
            for n in orders:
                outgoing = self.needs.get((p, n), {})
                self.classes[p, n] = bisect_right(bounds, n), tuple(sorted(outgoing.items()))

    def solve(self, running, fixed, package, choices, paid, budget):
        """Return a compatible extension, trying preferred closures first.

        At least one end of every relevant broken edge is already fixed.
        Branch on all feasible versions of the other end. A solution cannot
        omit that package, and each branch fixes one more package.
        """
        moves = fixed.copy()
        def extend(p, candidates, remaining, primary=False):
            if p in moves or p not in running:
                return False
            seen = set()
            for n in candidates:
                if n <= running[p]:
                    continue
                price = int(p[0] == "plain" or (p, n) not in paid)
                if price > remaining:
                    continue
                if not primary:
                    equivalent = self.classes[p, n], price
                    if equivalent in seen:
                        continue
                    seen.add(equivalent)
                moves[p] = n
                other = broken(self.needs, running, moves)
                if other is None or extend(other, self.available.get(other, ()), remaining - price):
                    return True
                del moves[p]
            return False

        if extend(package, choices, budget, True):
            return tuple(sorted((p, n) for p, n in moves.items() if p not in fixed))
        return ()


def group_score(members, cost):
    return sum(score for score, _ in members) * 1000 // cost


def compatible_plan(state, slots, nominations):
    constraints = Constraints(state)
    installed = {}
    proposals = defaultdict(list)
    candidates = []
    first = {}
    for score, d, package, choices in nominations:
        if d not in installed:
            installed[d] = {p: version(p[0], v) for p, v in state.inventory[d].items()}
        running = installed[d]
        cache_key = frozenset(running.items()), package, choices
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
