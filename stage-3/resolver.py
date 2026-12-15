"""Simultaneous upgrade feasibility with version domains stored as bit sets."""
from bisect import bisect_left
from collections import defaultdict


class Constraints:
    def __init__(self, catalog):
        # Versions in a package are indexed in ecosystem order. A mask of
        # allowable versions can then be intersected for each incident edge.
        self.names = {p: list(c.coverage) for p, c in catalog.items()}
        self.index = {p: {v: i for i, v in enumerate(rows)}
                      for p, rows in self.names.items()}
        self.available = {p: sum(1 << i for i, v in enumerate(self.names[p])
                                 if v not in c.yanked) for p, c in catalog.items()}
        self.allowed = {p: [{} for v in rows] for p, rows in self.names.items()}
        self.required = {}
        keys = {p: sorted(c.releases) for p, c in catalog.items()}
        reverse = defaultdict(lambda: defaultdict(int))
        for p, package in catalog.items():
            for i, v in enumerate(self.names[p]):
                needs = package.needs[v]
                if needs:
                    self.required[p, i] = needs.keys()
                for q, (lo, hi) in needs.items():
                    target = keys.get(q, ())
                    left = bisect_left(target, lo) if lo else 0
                    right = bisect_left(target, hi) if hi else len(target)
                    self.allowed[p][i][q] = (1 << right) - (1 << left)
                    # Outside the requested interval this release of p is
                    # forbidden if q moves, even if p would stay unchanged.
                    changes = reverse[q, p]
                    changes[0] ^= 1 << i
                    changes[left] ^= 1 << i
                    changes[right] ^= 1 << i

        for (q, p), changes in reverse.items():
            permitted = (1 << len(self.names[p])) - 1
            for i, edges in enumerate(self.allowed.get(q, ())):
                permitted ^= changes.get(i, 0)
                edges[p] = edges.get(p, -1) & permitted

    def inventory(self, running):
        return Inventory(self, running)


class Inventory:
    def __init__(self, rules, running):
        self.rules = rules
        self.current = {p: 1 << rules.index[p][v] for p, v in running.items()}
        self.domains = {p: bit | (rules.available[p] & -(bit << 1))
                        for p, bit in self.current.items()}
        self.cache = {}
        self.impossible = set()

    def assign(self, domains, p, i):
        # Only edges incident to changed packages are constrained. An
        # unrelated violation between unchanged packages is not a blocker.
        bit = 1 << i
        if not domains[p] & bit:
            return False
        for q in self.rules.required.get((p, i), ()):
            if q not in domains:
                return False
        domains[p] = bit
        for q, allowed in self.rules.allowed[p][i].items():
            if q in domains:
                domains[q] &= allowed
                if not domains[q]:
                    return False
        return True

    def extend(self, fixed, root, target, budget, paid):
        """Find a closure, keeping existing choices fixed and counting only new slots."""
        if not fixed and not paid:
            key = root, target, budget
            if key not in self.cache:
                self.cache[key] = self.solve(self.domains.copy(), root, target, budget, paid)
            return self.cache[key]
        domains = self.domains.copy()
        for p, i in fixed.items():
            if not self.assign(domains, p, i):
                return None
        # Fixed assignments have already propagated all their constraints.
        return self.solve(domains, root, target, budget, paid, fixed)

    def solve(self, domains, root, target, budget, paid, fixed=()):
        chosen = {}
        if not self.assign(domains, root, target):
            return None
        chosen[root] = target
        pricing = tuple(paid.get(p, 0) for p in self.current) if paid else ()

        def visit(remaining, left):
            if left < 0:
                return None
            forced = None
            size = None
            minimum = 0
            for p, possible in remaining.items():
                if possible & self.current[p] or p in chosen or p in fixed:
                    continue
                if not possible & paid.get(p, 0):
                    minimum += 1
                    if minimum > left:
                        return None
                count = possible.bit_count()
                if size is None or count < size:
                    forced, size = p, count
            if forced is None:
                return chosen.copy()

            # An assigned release has already propagated all its incident
            # edges. Different ancestor versions can leave exactly the same
            # remaining domains and costs. Disprove each such suffix once.
            state = (left, pricing, tuple(0 if q in chosen or q in fixed else values
                                          for q, values in remaining.items()))
            if state in self.impossible:
                return None

            # Every solution has to move this package, since it cannot
            # keep its current version. Try every compatible newer value,
            # already-paid targets first. No hop or candidate limit.
            p = forced
            options = remaining[p]
            free = paid.get(p, 0)
            for cost, group in enumerate((options & free, options & ~free)):
                if cost > left:
                    break
                while group:
                    i = group.bit_length() - 1
                    group ^= 1 << i
                    branch = remaining.copy()
                    if self.assign(branch, p, i):
                        chosen[p] = i
                        result = visit(branch, left - cost)
                        if result is not None:
                            return result
                        del chosen[p]
            self.impossible.add(state)
            return None

        return visit(domains, budget - int(not paid.get(root, 0) & (1 << target)))
