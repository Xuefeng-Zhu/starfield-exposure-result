"""Paths to installed packages. A listed dependency is an edge even if its range fails."""

from versions import version_key


def origins(installed, requirements):
    paths = {package: [] for package in installed}
    edges = {}
    roots = set(installed)
    for (eco, name), version in installed.items():
        key = eco, name, version_key(eco, version)
        children = [(eco, item["package"]) for item in requirements.get(key, ())]
        children = [child for child in children if child in installed]
        edges[eco, name] = children
        roots.difference_update(children)
    for root in sorted(roots):
        pending = [root]
        seen = set()
        while pending:
            package = pending.pop()
            if package not in seen:
                paths[package].append(root[1])
                pending.extend(edges[package])
                seen.add(package)
    return paths
