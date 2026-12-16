from versions import version_key


def top_level_sources(packages, releases):
    """Reachability uses installed requirement edges even when the range fails."""
    edges = {}
    required = set()
    for key, text in packages.items():
        ecosystem, _package = key
        release = releases[key][version_key(ecosystem, text)]
        neighbours = [
            (ecosystem, dependency["package"])
            for dependency in release.requires
            if (ecosystem, dependency["package"]) in packages
        ]
        edges[key] = neighbours
        required.update(neighbours)

    sources = {key: [] for key in packages}
    for root in sorted(edges.keys() - required):
        stack = [root]
        visited = set()
        while stack:
            key = stack.pop()
            if key in visited:
                continue
            visited.add(key)
            sources[key].append(root[1])
            stack.extend(edges[key])
    return sources
