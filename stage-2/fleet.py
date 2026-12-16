from collections import defaultdict
from dataclasses import dataclass, field

import validation as check
from versions import version_key


NO_EXPOSURES = frozenset()


def inventory(packages):
    return {check.package_key(row): row["version"] for row in packages}


@dataclass
class Deployment:
    deployment_id: str
    team_id: str
    criticality: int
    windows: list[int]
    packages: dict[tuple[str, str], str] = field(default_factory=dict)
    last_scan_day: int | None = None

    def record(self, *, packages=None, scan_day=None):
        if packages is None:
            packages = [
                {"ecosystem": ecosystem, "package": package, "version": version}
                for (ecosystem, package), version in sorted(self.packages.items())
            ]
        return {
            "deployment_id": self.deployment_id,
            "team_id": self.team_id,
            "criticality": self.criticality,
            "windows": self.windows,
            "packages": packages,
            "last_scan_day": self.last_scan_day if scan_day is None else scan_day,
        }


@dataclass
class Advisory:
    record: dict
    intervals: tuple = field(init=False)
    delay: int = field(init=False)
    matches: dict = field(default_factory=dict, init=False)

    def __post_init__(self):
        ecosystem = self.record["ecosystem"]
        self.intervals = tuple(
            (
                None if item["introduced"] is None else version_key(ecosystem, item["introduced"]),
                None if item["fixed"] is None else version_key(ecosystem, item["fixed"]),
            )
            for item in self.record["ranges"]
        )
        self.delay = check.fix_delay(self.record["severity"])

    def affects(self, version):
        if version not in self.matches:
            self.matches[version] = any(
                (low is None or low <= version) and (high is None or version < high)
                for low, high in self.intervals
            )
        return self.matches[version]


@dataclass
class Release:
    version: str
    day: int
    yanked: bool = False


class Fleet:
    """In-memory projection of the committed journal."""

    def __init__(self, seed):
        self.seed = seed
        self.day = 0
        self.deployments = {}
        self.teams = set()
        self.tokens = {}
        self.callers = {}
        self.used_tokens = set()
        self.releases = defaultdict(dict)
        self.advisories = {}
        self.by_package = defaultdict(dict)
        self.coverage = defaultdict(dict)
        self.coverage_sets = defaultdict(dict)
        self.installed = defaultdict(dict)
        self.exposures = {}
        self.plans = {}
        self.freezes = defaultdict(list)
        self._summary = None
        if seed is None:
            return
        for role in ("feed", "scanner", "ops"):
            self.set_token(role, seed[f"{role}_token"])
        for team in seed["teams"]:
            self.teams.add(team["team_id"])
            self.set_token(f"team:{team['team_id']}", team["token"])
        for row in seed["deployments"]:
            self.deployments[row["deployment_id"]] = Deployment(**row)
            self.exposures[row["deployment_id"]] = {}

    def set_token(self, caller, token):
        if caller in self.callers:
            del self.tokens[self.callers[caller]]
        self.callers[caller] = token
        self.tokens[token] = caller
        self.used_tokens.add(token)

    def deployment(self, deployment_id, caller):
        deployment = self.deployments.get(deployment_id)
        if deployment is None or (caller.startswith("team:") and caller != f"team:{deployment.team_id}"):
            check.missing()
        return deployment

    def advisory(self, advisory_id):
        if advisory_id not in self.advisories:
            check.missing()
        return self.advisories[advisory_id]

    def propose(self, action, target, body, policy, reference, *, caller="ops"):
        """Prepare the result without changing the projection."""
        if body["day"] < self.day:
            check.conflict("stale_time", "The request day precedes the latest accepted day.")
        if action == "plan":
            return self.plan(body, policy, reference)
        if action == "freeze":
            self.deployment(body["deployment_id"], caller)
        return getattr(self, f"prepare_{action}")(target, body)

    def prepare_release(self, _target, body):
        key = check.package_key(body)
        if version_key(key[0], body["version"]) in self.releases.get(key, {}):
            check.conflict("already_released", "This package version is already released.")
        return 201, {"release": dict(body, ecosystem=key[0])}

    def prepare_yank(self, _target, body):
        key = check.package_key(body)
        release = self.releases.get(key, {}).get(version_key(key[0], body["version"]))
        if release is None:
            check.conflict("unknown_release", "The yank names an unreleased package version.")
        if release.yanked:
            check.conflict("already_yanked", "The release is already yanked.")
        return 200, {"yank": dict(body, ecosystem=key[0], version=release.version)}

    def prepare_freeze(self, _target, body):
        return 201, {"freeze": body}

    def prepare_advisory(self, _target, body):
        if body["advisory_id"] in self.advisories:
            check.conflict("already_exists", "This advisory ID is already published.")
        record = {name: value for name, value in body.items() if name != "day"}
        record.update(ecosystem=body.get("ecosystem", "plain"), published_day=body["day"], exploited_day=None)
        return 201, {"advisory": record}

    def prepare_exploited(self, target, body):
        record = self.advisories[target].record
        if record["exploited_day"] is not None:
            check.conflict("already_exploited", "This advisory is already flagged.")
        return 200, {"advisory": dict(record, exploited_day=body["day"])}

    def require_scan_releases(self, packages):
        for item in packages:
            key = check.package_key(item)
            if version_key(key[0], item["version"]) not in self.releases.get(key, {}):
                check.conflict("unknown_release", "The scan names an unreleased package version.")

    def prepare_scan(self, target, body):
        self.require_scan_releases(body["packages"])
        packages = [
            item if "ecosystem" in item else dict(item, ecosystem="plain")
            for item in sorted(body["packages"], key=check.package_key)
        ]
        record = self.deployments[target].record(
            packages=packages,
            scan_day=body["day"],
        )
        return 200, {"deployment": record}

    def prepare_change(self, target, body):
        record = self.deployments[target].record()
        record.update({name: value for name, value in body.items() if name != "day"})
        return 200, {"deployment": record}

    def prepare_token_change(self, _target, body):
        if "team_id" in body and body["team_id"] not in self.teams:
            check.missing()
        if body["token"] in self.used_tokens:
            check.conflict("token_taken", "This token is already in use or has been used.")
        record = {name: value for name, value in body.items() if name != "token"}
        return 200, {"token": record}

    def plan(self, body, policy, reference):
        day, slots = body["day"], body["slots"]
        if day in self.plans:
            check.conflict("already_planned", "There is already a plan for this day.")
        upgrades = []
        if slots:
            exposures = self.policy_exposures(day)
            releases = {
                key: [release.version for _, release in sorted(versions.items()) if not release.yanked]
                for key, versions in self.releases.items()
            }
            advisories = {
                key: [item.record for item in group.values()]
                for key, group in self.by_package.items()
            }
            candidates = {
                "exposures": exposures, "releases": releases, "advisories": advisories,
                "version_key": version_key,
            }
            upgrades = policy(day, slots, candidates, reference=reference)
        return 201, {"plan": {"day": day, "slots": slots, "upgrades": upgrades}}

    def accept(self, action, target, body, result):
        """Apply a successful command after its result is durable, or during replay."""
        getattr(self, f"apply_{action}")(target, body, result)
        self.day = body["day"]
        self._summary = None

    def apply_release(self, _target, body, _result):
        key = check.package_key(body)
        self.releases[key][version_key(key[0], body["version"])] = Release(body["version"], body["day"])

    def apply_yank(self, _target, body, _result):
        key = check.package_key(body)
        self.releases[key][version_key(key[0], body["version"])].yanked = True

    def apply_freeze(self, _target, body, _result):
        self.freezes[body["deployment_id"]].append((body["from"], body["until"]))

    def apply_advisory(self, _target, body, result):
        record = dict(result["advisory"], ecosystem=body.get("ecosystem", "plain"))
        advisory = Advisory(record)
        advisory_id, package = record["advisory_id"], check.package_key(record)
        self.advisories[advisory_id] = advisory
        self.by_package[package][advisory_id] = advisory
        self.coverage.pop(package, None)
        self.coverage_sets.pop(package, None)
        day = body["day"]
        for deployment_id, version in self.installed.get(package, {}).items():
            if advisory.affects(version_key(package[0], version)):
                self.exposures[deployment_id][advisory_id] = (day, day + advisory.delay)

    def apply_exploited(self, target, _body, result):
        advisory = self.advisories[target]
        advisory.record = dict(result["advisory"], ecosystem=advisory.record["ecosystem"])

    def apply_scan(self, target, body, _result):
        deployment = self.deployments[target]
        next_packages = inventory(body["packages"])
        prior_packages = deployment.packages
        day = body["day"]
        for package in prior_packages.keys() | next_packages.keys():
            old_version = prior_packages.get(package)
            new_version = next_packages.get(package)
            if old_version != new_version:
                self.record_installation(target, package, old_version, new_version, day)
        deployment.packages = next_packages
        deployment.last_scan_day = day

    def matching_advisories(self, package, version):
        advisories = self.by_package.get(package)
        if version is None or not advisories:
            return NO_EXPOSURES
        by_version = self.coverage[package]
        if version not in by_version:
            numeric = version_key(package[0], version)
            matches = frozenset(aid for aid, advisory in advisories.items() if advisory.affects(numeric))
            by_version[version] = self.coverage_sets[package].setdefault(matches, matches)
        return by_version[version]

    def record_installation(self, deployment_id, package, prior, version, day):
        if version is None:
            del self.installed[package][deployment_id]
        else:
            self.installed[package][deployment_id] = version
        before = self.matching_advisories(package, prior)
        after = self.matching_advisories(package, version)
        if before is after:
            return
        opened = self.exposures[deployment_id]
        for advisory_id in before - after:
            del opened[advisory_id]
        for advisory_id in after - before:
            advisory = self.advisories[advisory_id]
            opened[advisory_id] = (day, day + advisory.delay)

    def apply_change(self, target, body, _result):
        deployment = self.deployments[target]
        if "criticality" in body:
            deployment.criticality = body["criticality"]
        if "windows" in body:
            deployment.windows = body["windows"]

    def apply_token_change(self, _target, body, _result):
        caller = f"team:{body['team_id']}" if "team_id" in body else body["role"]
        self.set_token(caller, body["token"])

    def apply_plan(self, _target, body, result):
        plan = result["plan"]
        upgrades = [dict(item, ecosystem=item.get("ecosystem", "plain")) for item in plan["upgrades"]]
        self.plans[body["day"]] = dict(plan, upgrades=upgrades)

    def exposure_record(self, deployment, advisory, days, day):
        ecosystem, package = check.package_key(advisory)
        opened_day, fix_by = days
        exploited_day = advisory["exploited_day"]
        return {
            "deployment_id": deployment.deployment_id,
            "advisory_id": advisory["advisory_id"],
            "ecosystem": ecosystem,
            "package": package,
            "version": deployment.packages[(ecosystem, package)],
            "opened_day": opened_day,
            "fix_by": fix_by,
            "exploited": exploited_day is not None and exploited_day <= day,
            "overdue": day > fix_by,
        }

    def list_exposures(self, caller, deployment_id, limit, after, ecosystem):
        ids = (deployment_id,) if deployment_id is not None else sorted(self.deployments)
        rows = []
        for key in ids:
            deployment = self.deployments[key]
            if caller.startswith("team:") and caller != f"team:{deployment.team_id}":
                continue
            if after is not None and key < after[0]:
                continue
            opened = self.exposures[key]
            for advisory_id in sorted(opened):
                if after is not None and (key, advisory_id) <= after:
                    continue
                advisory = self.advisories[advisory_id].record
                if ecosystem is not None and advisory["ecosystem"] != ecosystem:
                    continue
                if len(rows) == limit:
                    return {"exposures": rows, "has_more": True}
                rows.append(self.exposure_record(deployment, advisory, opened[advisory_id], self.day))
        return {"exposures": rows, "has_more": False}

    def policy_exposures(self, day):
        for deployment_id, opened in self.exposures.items():
            deployment = self.deployments[deployment_id]
            if day % 7 not in deployment.windows:
                continue
            if any(start <= day <= end for start, end in self.freezes.get(deployment_id, ())):
                continue
            for advisory_id, dates in opened.items():
                advisory = self.advisories[advisory_id].record
                row = self.exposure_record(deployment, advisory, dates, day)
                row.update(
                    ranges=advisory["ranges"],
                    severity=advisory["severity"],
                    likelihood=advisory["likelihood"],
                    criticality=deployment.criticality,
                    windows=deployment.windows,
                    weight=weight(
                        deployment.criticality, advisory["severity"], row["exploited"], row["overdue"],
                    ),
                )
                yield row

    def summary(self):
        if self._summary is None:
            count = overdue = exploited_open = risk = 0
            for deployment_id, opened in self.exposures.items():
                criticality = self.deployments[deployment_id].criticality
                count += len(opened)
                for advisory_id, (_opened_day, fix_by) in opened.items():
                    advisory = self.advisories[advisory_id].record
                    exploited = advisory["exploited_day"] is not None
                    late = self.day > fix_by
                    overdue += late
                    exploited_open += exploited
                    risk += weight(criticality, advisory["severity"], exploited, late)
            self._summary = {
                "day": self.day,
                "open_exposures": count,
                "overdue": overdue,
                "exploited_open": exploited_open,
                "risk": risk,
            }
        return self._summary


def weight(criticality, severity, exploited, overdue):
    return criticality * severity * (10 if exploited else 1) * (5 if overdue else 1)
