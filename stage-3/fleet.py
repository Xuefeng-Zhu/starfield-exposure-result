from collections import defaultdict
from dataclasses import dataclass, field

import validation as check
from dependencies import top_level_sources
from history import FleetHistory, RiskTotals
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
    via: dict | None = field(default=None, init=False)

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
    requires: tuple
    yanked: bool = False


class Fleet:
    """In-memory projection of the committed journal."""

    def __init__(self, seed, *, record_history=True):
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
        self.risk = None
        self.history_floor = 0
        self.history = None
        if seed is None:
            if record_history:
                self.start_history(0)
            return
        for role in ("feed", "scanner", "ops"):
            self.set_token(role, seed[f"{role}_token"])
        for team in seed["teams"]:
            self.teams.add(team["team_id"])
            self.set_token(f"team:{team['team_id']}", team["token"])
        for row in seed["deployments"]:
            self.deployments[row["deployment_id"]] = Deployment(**row)
            self.exposures[row["deployment_id"]] = {}
        if record_history:
            self.start_history(0)

    def start_history(self, floor):
        self.history_floor = floor
        self.risk = RiskTotals(self.day)
        for deployment_id, current in self.exposures.items():
            criticality = self.deployments[deployment_id].criticality
            for advisory_id, (_opened, fix_by) in current.items():
                record = self.advisories[advisory_id].record
                self.risk.update(1, criticality, record["severity"], record["exploited_day"] is not None, fix_by)
        self.history = FleetHistory(floor, self.deployments, self.exposures, self.risk)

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

    def deployment_record(self, deployment_id, caller, as_of):
        deployment = self.deployment(deployment_id, caller)
        if as_of is None or as_of == self.day:
            return deployment.record()
        packages, last_scan = self.history.scans[deployment_id].at(as_of)
        criticality, windows = self.history.settings[deployment_id].at(as_of)
        snapshot = Deployment(deployment_id, deployment.team_id, criticality, windows, packages, last_scan)
        return snapshot.record()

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
        return 201, {"release": dict(body, ecosystem=key[0], requires=body.get("requires", []))}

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
            installations = self.eligible_installations(day)
            exposures = self.policy_exposures(day, installations)
            releases = {
                key: [release.version for _, release in sorted(versions.items()) if not release.yanked]
                for key, versions in self.releases.items()
            }
            advisories = {
                key: [item.record for item in group.values()]
                for key, group in self.by_package.items()
            }
            requirements = {
                key: {version: release.requires for version, release in versions.items()}
                for key, versions in self.releases.items()
            }
            candidates = {
                "exposures": exposures, "releases": releases, "advisories": advisories,
                "version_key": version_key, "installations": installations, "requirements": requirements,
            }
            upgrades = policy(day, slots, candidates, reference=reference)
        return 201, {"plan": {"day": day, "slots": slots, "upgrades": upgrades}}

    def accept(self, action, target, body, result, *, scan_packages=None):
        """Apply a successful command after its result is durable, or during replay."""
        day = body["day"]
        if self.history is not None and day > self.day:
            self.history.risk.record(self.day, self.risk.snapshot())
            self.risk.advance(day)
        if scan_packages is None:
            getattr(self, f"apply_{action}")(target, body, result)
        else:
            self.apply_inventory(target, scan_packages, day)
        self.day = day

    def apply_release(self, _target, body, _result):
        key = check.package_key(body)
        self.releases[key][version_key(key[0], body["version"])] = Release(
            body["version"], body["day"], tuple(body.get("requires", ())),
        )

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
                fix_by = day + advisory.delay
                self.exposures[deployment_id][advisory_id] = (day, fix_by)
                if self.history is not None:
                    self.history.transition(deployment_id, (), (advisory_id,), day)
                    criticality = self.deployments[deployment_id].criticality
                    self.risk.update(1, criticality, record["severity"], False, fix_by)

    def apply_exploited(self, target, _body, result):
        advisory = self.advisories[target]
        if self.risk is not None:
            severity = advisory.record["severity"]
            for deployment_id, opened in self.exposures.items():
                dates = opened.get(target)
                if dates is not None:
                    criticality = self.deployments[deployment_id].criticality
                    self.risk.update(-1, criticality, severity, False, dates[1])
                    self.risk.update(1, criticality, severity, True, dates[1])
        advisory.record = dict(result["advisory"], ecosystem=advisory.record["ecosystem"])

    def apply_scan(self, target, body, _result):
        self.apply_inventory(target, inventory(body["packages"]), body["day"])

    def apply_inventory(self, target, next_packages, day):
        deployment = self.deployments[target]
        prior_packages = deployment.packages
        for package in prior_packages.keys() | next_packages.keys():
            old_version = prior_packages.get(package)
            new_version = next_packages.get(package)
            if old_version != new_version:
                self.record_installation(target, package, old_version, new_version, day)
        if next_packages != prior_packages:
            deployment.via = None
        deployment.packages = next_packages
        deployment.last_scan_day = day
        if self.history is not None:
            self.history.scans[target].record(day, (next_packages, day))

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
        if package not in self.by_package:
            return
        before = self.matching_advisories(package, prior)
        after = self.matching_advisories(package, version)
        if before is after:
            return
        opened = self.exposures[deployment_id]
        closing, opening = before - after, after - before
        criticality = self.deployments[deployment_id].criticality
        for advisory_id in closing:
            _opened, fix_by = opened.pop(advisory_id)
            if self.risk is not None:
                record = self.advisories[advisory_id].record
                self.risk.update(-1, criticality, record["severity"], record["exploited_day"] is not None, fix_by)
        for advisory_id in opening:
            advisory = self.advisories[advisory_id]
            fix_by = day + advisory.delay
            opened[advisory_id] = (day, fix_by)
            if self.risk is not None:
                record = advisory.record
                self.risk.update(1, criticality, record["severity"], record["exploited_day"] is not None, fix_by)
        if self.history is not None:
            self.history.transition(deployment_id, closing, opening, day)

    def apply_change(self, target, body, _result):
        deployment = self.deployments[target]
        if "criticality" in body:
            if self.risk is not None and deployment.criticality != body["criticality"]:
                for advisory_id, (_opened, fix_by) in self.exposures[target].items():
                    record = self.advisories[advisory_id].record
                    severity, exploited = record["severity"], record["exploited_day"] is not None
                    self.risk.update(-1, deployment.criticality, severity, exploited, fix_by)
                    self.risk.update(1, body["criticality"], severity, exploited, fix_by)
            deployment.criticality = body["criticality"]
        if "windows" in body:
            deployment.windows = body["windows"]
        if self.history is not None:
            self.history.settings[target].record(body["day"], (deployment.criticality, deployment.windows))

    def apply_token_change(self, _target, body, _result):
        caller = f"team:{body['team_id']}" if "team_id" in body else body["role"]
        self.set_token(caller, body["token"])

    def apply_plan(self, _target, body, result):
        plan = result["plan"]
        upgrades = [dict(item, ecosystem=item.get("ecosystem", "plain")) for item in plan["upgrades"]]
        self.plans[body["day"]] = dict(plan, upgrades=upgrades)

    def exposure_record(self, deployment_id, packages, via, advisory, days, day):
        ecosystem, package = check.package_key(advisory)
        opened_day, fix_by = days
        exploited_day = advisory["exploited_day"]
        return {
            "deployment_id": deployment_id,
            "advisory_id": advisory["advisory_id"],
            "ecosystem": ecosystem,
            "package": package,
            "version": packages[(ecosystem, package)],
            "via": via.get((ecosystem, package), []),
            "opened_day": opened_day,
            "fix_by": fix_by,
            "exploited": exploited_day is not None and exploited_day <= day,
            "overdue": day > fix_by,
        }

    def current_sources(self, deployment):
        if deployment.via is None:
            deployment.via = top_level_sources(deployment.packages, self.releases)
        return deployment.via

    def list_exposures(self, caller, deployment_id, limit, after, ecosystem, as_of):
        ids = (deployment_id,) if deployment_id is not None else sorted(self.deployments)
        day = self.day if as_of is None else as_of
        historical = day < self.day
        if historical and not self.history.summary(day)["open_exposures"]:
            return {"exposures": [], "has_more": False}
        day_code = self.history.day_code(day) if historical else None
        matching_advisories = None if ecosystem is None else {
            advisory_id for advisory_id, advisory in self.advisories.items()
            if advisory.record["ecosystem"] == ecosystem
        }
        rows = []
        for key in ids:
            deployment = self.deployments[key]
            if caller.startswith("team:") and caller != f"team:{deployment.team_id}":
                continue
            if after is not None and key < after[0]:
                continue
            if historical:
                opened = self.history.exposures[key]
                packages, _scan_day = self.history.scans[key].at(day)
            else:
                opened = self.exposures[key]
                packages = deployment.packages
            via = None
            advisory_ids = opened.keys() if matching_advisories is None else opened.keys() & matching_advisories
            for advisory_id in sorted(advisory_ids):
                if after is not None and (key, advisory_id) <= after:
                    continue
                advisory = self.advisories[advisory_id]
                if historical:
                    started = self.history.opened_at(opened[advisory_id], day_code)
                    if started is None:
                        continue
                    dates = (started, started + advisory.delay)
                else:
                    dates = opened[advisory_id]
                if len(rows) == limit:
                    return {"exposures": rows, "has_more": True}
                if via is None:
                    via = top_level_sources(packages, self.releases) if historical else self.current_sources(deployment)
                rows.append(self.exposure_record(key, packages, via, advisory.record, dates, day))
        return {"exposures": rows, "has_more": False}

    def eligible_installations(self, day):
        weekday = day % 7
        return {
            key: deployment.packages for key, deployment in self.deployments.items()
            if weekday in deployment.windows and not any(
                start <= day <= end for start, end in self.freezes.get(key, ())
            )
        }

    def policy_exposures(self, day, installations=None):
        if installations is None:
            installations = self.eligible_installations(day)
        advisory_data = {}
        for advisory_id, entry in self.advisories.items():
            record = entry.record
            flagged = record["exploited_day"]
            multiplier = 10 if flagged is not None and flagged <= day else 1
            advisory_data[advisory_id] = (
                record["ecosystem"], record["package"], record["ranges"], record["severity"] * multiplier,
            )
        for deployment_id in installations:
            opened = self.exposures[deployment_id]
            if not opened:
                continue
            deployment = self.deployments[deployment_id]
            criticality = deployment.criticality
            windows = deployment.windows
            for advisory_id, (_opened_day, fix_by) in opened.items():
                ecosystem, package, ranges, base_weight = advisory_data[advisory_id]
                yield {
                    "deployment_id": deployment_id, "advisory_id": advisory_id,
                    "ecosystem": ecosystem, "package": package, "ranges": ranges,
                    "criticality": criticality, "windows": windows, "fix_by": fix_by,
                    "weight": criticality * base_weight * (5 if day > fix_by else 1),
                }

    def summary(self, as_of=None):
        if as_of is not None and as_of < self.day:
            return self.history.summary(as_of)
        return self.risk.summary()
