from collections import defaultdict
from dataclasses import dataclass, field

import validation as check
from dependencies import top_level_sources
from history import FleetHistory, RiskTotals
from retroactive import compile_exploit, late_scan_effect, same_version
from temporal import Advisory, Timeline, open_episode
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
        self.sequence = 0
        self.moment = (0, 0)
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
        self.acceptances = {}
        self.scans = defaultdict(Timeline)
        self.late_effects = {}
        self.first_late = defaultdict(dict)
        self.late_flags = []
        self.revised_summaries = {}
        self.risk = None
        self.history_floor = 0
        self.prior_floor = 0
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
                until = self.accepted_until(deployment_id, advisory_id, self.day)
                self.risk.update(1, criticality, record["severity"], record["exploited_day"] is not None, fix_by, until)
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
        packages, last_scan = self.packages_at(deployment_id, as_of, self.day)
        criticality, windows = self.history.settings[deployment_id].at(as_of)
        snapshot = Deployment(deployment_id, deployment.team_id, criticality, windows, packages, last_scan)
        return snapshot.record()

    def packages_at(self, deployment_id, day, known):
        timeline = self.scans.get(deployment_id)
        observation = None if timeline is None else timeline.at(day, known)
        return ({}, None) if observation is None else (observation.value, observation.moment[0])

    def advisory(self, advisory_id):
        if advisory_id not in self.advisories:
            check.missing()
        return self.advisories[advisory_id]

    def propose(self, action, target, body, policy, reference, *, caller="ops"):
        """Prepare the result without changing the projection."""
        earliest = max(self.day - 14, self.prior_floor) if action == "scan" else self.day
        if body["day"] < earliest:
            check.conflict("stale_time", "The request day precedes the latest accepted day.")
        if action == "plan":
            return self.plan(body, policy, reference)
        if action in {"freeze", "acceptance"}:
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

    def prepare_acceptance(self, _target, body):
        deployment_id, advisory_id = body["deployment_id"], body["advisory_id"]
        if advisory_id not in self.exposures[deployment_id]:
            check.conflict("not_exposed", "This deployment has no open exposure to the advisory.")
        return 201, {"acceptance": {
            "deployment_id": deployment_id, "advisory_id": advisory_id,
            "from": body["day"], "until": body["until"],
        }}

    def prepare_advisory(self, _target, body):
        if body["advisory_id"] in self.advisories:
            check.conflict("already_exists", "This advisory ID is already published.")
        record = {name: value for name, value in body.items() if name != "day"}
        record.update(
            ecosystem=body.get("ecosystem", "plain"), published_day=body["day"], exploited_day=None,
            amended_day=None, withdrawn_day=None,
        )
        return 201, {"advisory": record}

    def active_advisory(self, target):
        record = self.advisories[target].record
        if record["withdrawn_day"] is not None:
            check.conflict("withdrawn", "This advisory is withdrawn.")
        return record

    def prepare_amendment(self, target, body):
        record = dict(self.active_advisory(target))
        record.update({key: body[key] for key in ("ranges", "severity") if key in body})
        record["amended_day"] = body["day"]
        return 200, {"advisory": record}

    def prepare_withdrawal(self, target, body):
        return 200, {"advisory": dict(self.active_advisory(target), withdrawn_day=body["day"])}

    def prepare_exploited(self, target, body):
        record = self.active_advisory(target)
        if record["exploited_day"] is not None:
            check.conflict("already_exploited", "This advisory is already flagged.")
        since = body.get("since", body["day"])
        if since < record["published_day"]:
            check.conflict("before_publication", "The exploit predates advisory publication.")
        return 200, {"advisory": dict(record, exploited_day=since)}

    def require_scan_releases(self, packages):
        for item in packages:
            key = check.package_key(item)
            if version_key(key[0], item["version"]) not in self.releases.get(key, {}):
                check.conflict("unknown_release", "The scan names an unreleased package version.")

    def prepare_scan(self, target, body):
        self.require_scan_releases(body["packages"])
        deployment = self.deployments[target]
        if deployment.last_scan_day is not None and body["day"] < deployment.last_scan_day:
            return 200, {"deployment": deployment.record()}
        packages = [
            item if "ecosystem" in item else dict(item, ecosystem="plain")
            for item in sorted(body["packages"], key=check.package_key)
        ]
        record = deployment.record(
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
                key: [item.record for item in group.values() if item.record["withdrawn_day"] is None]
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
        self.day = max(self.day, day)
        self.sequence += 1
        self.moment = (day, self.sequence)
        self.revised_summaries.clear()
        if scan_packages is None:
            getattr(self, f"apply_{action}")(target, body, result)
        else:
            self.apply_inventory(target, scan_packages, day)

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

    def accepted_until(self, deployment_id, advisory_id, day):
        intervals = self.acceptances.get((deployment_id, advisory_id))
        if intervals is None:
            return None
        return max((end for start, end in intervals if start <= day <= end), default=None)

    def change_risk(self, count, deployment_id, advisory_id, fix_by, *, severity=None, criticality=None):
        if self.risk is None:
            return
        advisory = self.advisories[advisory_id]
        if severity is None:
            severity = advisory.record["severity"]
        if criticality is None:
            criticality = self.deployments[deployment_id].criticality
        until = self.accepted_until(deployment_id, advisory_id, self.day)
        self.risk.update(
            count, criticality, severity, advisory.exploited(self.day, self.day), fix_by, until,
        )

    def replace_exposure(self, deployment_id, advisory_id, opened_day, *, old_severity=None):
        current = self.exposures[deployment_id]
        before = current.get(advisory_id)
        advisory = self.advisories[advisory_id]
        after = None if opened_day is None else (opened_day, opened_day + advisory.coverage.delay)
        if before == after and old_severity is None:
            return
        if before is not None:
            self.change_risk(-1, deployment_id, advisory_id, before[1], severity=old_severity)
        if after is None:
            current.pop(advisory_id, None)
        else:
            current[advisory_id] = after
            self.change_risk(1, deployment_id, advisory_id, after[1])
        if self.history is not None and (before is None) != (after is None):
            closing = (advisory_id,) if after is None else ()
            opening = (advisory_id,) if before is None else ()
            self.history.transition(deployment_id, closing, opening, self.day)

    def apply_acceptance(self, _target, body, _result):
        deployment_id, advisory_id = body["deployment_id"], body["advisory_id"]
        fix_by = self.exposures[deployment_id][advisory_id][1]
        self.change_risk(-1, deployment_id, advisory_id, fix_by)
        self.acceptances.setdefault((deployment_id, advisory_id), []).append((body["day"], body["until"]))
        self.change_risk(1, deployment_id, advisory_id, fix_by)

    def clear_coverage(self, package):
        self.coverage.pop(package, None)
        self.coverage_sets.pop(package, None)

    def apply_advisory(self, _target, body, result):
        record = dict(
            result["advisory"], ecosystem=body.get("ecosystem", "plain"),
            amended_day=None, withdrawn_day=None,
        )
        advisory = Advisory(record, self.moment, self.day)
        advisory_id, package = record["advisory_id"], check.package_key(record)
        self.advisories[advisory_id] = advisory
        self.by_package[package][advisory_id] = advisory
        self.clear_coverage(package)
        for deployment_id, version in self.installed.get(package, {}).items():
            if advisory.coverage.affects(version_key(package[0], version)):
                self.replace_exposure(deployment_id, advisory_id, body["day"])

    def apply_amendment(self, target, body, result):
        advisory = self.advisories[target]
        previous = advisory.record["severity"]
        advisory.revise(result["advisory"], self.moment, self.day)
        package = check.package_key(advisory.record)
        self.clear_coverage(package)
        old_severity = previous if previous != advisory.record["severity"] else None
        for deployment_id, version in self.installed.get(package, {}).items():
            prior = self.exposures[deployment_id].get(target)
            if advisory.coverage.affects(version_key(package[0], version)):
                opened = body["day"] if prior is None else prior[0]
            else:
                opened = None
            if prior is not None or opened is not None:
                self.replace_exposure(deployment_id, target, opened, old_severity=old_severity)

    def apply_withdrawal(self, target, _body, result):
        advisory = self.advisories[target]
        advisory.revise(result["advisory"], self.moment, self.day)
        package = check.package_key(advisory.record)
        self.clear_coverage(package)
        for deployment_id in self.installed.get(package, {}):
            self.replace_exposure(deployment_id, target, None)

    def apply_exploited(self, target, _body, result):
        advisory = self.advisories[target]
        if self.risk is not None:
            for deployment_id, opened in self.exposures.items():
                dates = opened.get(target)
                if dates is not None:
                    self.change_risk(-1, deployment_id, target, dates[1])
        advisory.flag(dict(advisory.record, exploited_day=result["advisory"]["exploited_day"]), self.day)
        since = advisory.record["exploited_day"]
        if self.history is not None and max(since, self.history_floor) < self.day:
            self.late_flags.append(compile_exploit(self, target, since))
        if self.risk is not None:
            for deployment_id, opened in self.exposures.items():
                dates = opened.get(target)
                if dates is not None:
                    self.change_risk(1, deployment_id, target, dates[1])

    def apply_scan(self, target, body, _result):
        self.apply_inventory(target, inventory(body["packages"]), body["day"])

    def apply_inventory(self, target, next_packages, day):
        deployment = self.deployments[target]
        timeline = self.scans[target]
        if day < self.day:
            previous, _previous_day = self.packages_at(target, day, self.day)
        else:
            previous = deployment.packages
        timeline.insert(self.moment, self.day, next_packages)
        difference = {
            package for package in previous.keys() | next_packages.keys()
            if previous.get(package) != next_packages.get(package)
        }
        if deployment.last_scan_day is None or day >= deployment.last_scan_day:
            if difference:
                deployment.via = None
            deployment.packages = next_packages
            deployment.last_scan_day = day
            for package in difference:
                version = next_packages.get(package)
                if version is None:
                    del self.installed[package][target]
                else:
                    self.installed[package][target] = version
                if day == self.day and package in self.by_package:
                    self.record_installation(target, package, previous.get(package), version, day)
        if day < self.day and difference:
            for package in difference:
                old_version, new_version = previous.get(package), next_packages.get(package)
                if same_version(package[0], old_version, new_version):
                    continue
                prior_late = self.first_late[target].get(package)
                self.first_late[target][package] = day if prior_late is None else min(prior_late, day)
                openings = late_scan_effect(self, target, package, day, old_version, new_version, prior_late=prior_late)
                for advisory_id, opened in openings.items():
                    self.replace_exposure(target, advisory_id, opened)

    def matching_advisories(self, package, version):
        advisories = self.by_package.get(package)
        if version is None or not advisories:
            return NO_EXPOSURES
        by_version = self.coverage[package]
        if version not in by_version:
            numeric = version_key(package[0], version)
            matches = frozenset(aid for aid, advisory in advisories.items() if advisory.coverage.affects(numeric))
            by_version[version] = self.coverage_sets[package].setdefault(matches, matches)
        return by_version[version]

    def record_installation(self, deployment_id, package, prior, version, day):
        before = self.matching_advisories(package, prior)
        after = self.matching_advisories(package, version)
        if before is after:
            return
        for advisory_id in before - after:
            self.replace_exposure(deployment_id, advisory_id, None)
        for advisory_id in after - before:
            self.replace_exposure(deployment_id, advisory_id, day)

    def apply_change(self, target, body, _result):
        deployment = self.deployments[target]
        if "criticality" in body:
            if self.risk is not None and deployment.criticality != body["criticality"]:
                for advisory_id, (_opened, fix_by) in self.exposures[target].items():
                    self.change_risk(-1, target, advisory_id, fix_by, criticality=deployment.criticality)
                    self.change_risk(1, target, advisory_id, fix_by, criticality=body["criticality"])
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

    def exposure_record(self, deployment_id, packages, via, advisory, dates, day, known):
        ecosystem, package = check.package_key(advisory.record)
        advisory_id = advisory.record["advisory_id"]
        opened_day, fix_by = dates
        until = self.accepted_until(deployment_id, advisory_id, day)
        return {
            "deployment_id": deployment_id,
            "advisory_id": advisory_id,
            "ecosystem": ecosystem,
            "package": package,
            "version": packages[(ecosystem, package)],
            "via": via.get((ecosystem, package), []),
            "opened_day": opened_day,
            "fix_by": fix_by,
            "accepted_until": until,
            "exploited": advisory.exploited(day, known),
            "overdue": until is None and day > fix_by,
        }

    def current_sources(self, deployment):
        if deployment.via is None:
            deployment.via = top_level_sources(deployment.packages, self.releases)
        return deployment.via

    def historical_opening(self, deployment_id, advisory_id, day, known, day_code):
        advisory = self.advisories[advisory_id]
        package = check.package_key(advisory.record)
        first = self.first_late.get(deployment_id, {}).get(package)
        timeline = self.history.exposures[deployment_id].get(advisory_id)
        if first is not None and first <= day:
            baseline = None
            if first > self.history_floor:
                cutoff = first - 1
                opening = self.history.opened_at(timeline, self.history.day_code(cutoff)) if timeline else None
                baseline = (cutoff, opening)
            return open_episode(self.scans[deployment_id], advisory, package, day, known, baseline=baseline)
        return None if timeline is None else self.history.opened_at(timeline, day_code)

    def historical_candidates(self, deployment_id, day):
        baseline = self.history.exposures[deployment_id].keys()
        changes = self.first_late.get(deployment_id)
        if not changes:
            return baseline
        return set(baseline).union(
            advisory_id
            for package, first in changes.items() if first <= day
            for advisory_id in self.by_package.get(package, ())
        )

    def list_exposures(self, caller, deployment_id, limit, after, ecosystem, as_of, known=None):
        ids = (deployment_id,) if deployment_id is not None else sorted(self.deployments)
        day = self.day if as_of is None else as_of
        known = self.day if known is None else known
        historical = day < self.day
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
                advisory_ids = self.historical_candidates(key, day)
                packages, _scan_day = self.packages_at(key, day, known)
                if not packages:
                    continue
            else:
                advisory_ids = self.exposures[key].keys()
                packages = deployment.packages
            via = None
            if matching_advisories is not None:
                advisory_ids = advisory_ids & matching_advisories
            for advisory_id in sorted(advisory_ids):
                if after is not None and (key, advisory_id) <= after:
                    continue
                advisory = self.advisories[advisory_id]
                if historical:
                    started = self.historical_opening(key, advisory_id, day, known, day_code)
                    if started is None:
                        continue
                    dates = (started, started + advisory.at(day, known).delay)
                else:
                    dates = self.exposures[key][advisory_id]
                if len(rows) == limit:
                    return {"exposures": rows, "has_more": True}
                if via is None:
                    via = top_level_sources(packages, self.releases) if historical else self.current_sources(deployment)
                rows.append(self.exposure_record(key, packages, via, advisory, dates, day, known))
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
            severity = record["severity"]
            multiplier = 10 if entry.exploited(day, self.day) else 1
            advisory_data[advisory_id] = (
                record["ecosystem"], record["package"], record["ranges"], severity, severity * multiplier,
            )
        for deployment_id in installations:
            opened = self.exposures[deployment_id]
            if not opened:
                continue
            deployment = self.deployments[deployment_id]
            criticality = deployment.criticality
            windows = deployment.windows
            for advisory_id, (_opened_day, fix_by) in opened.items():
                ecosystem, package, ranges, severity, base_weight = advisory_data[advisory_id]
                until = self.accepted_until(deployment_id, advisory_id, day) if self.acceptances else None
                yield {
                    "deployment_id": deployment_id, "advisory_id": advisory_id,
                    "ecosystem": ecosystem, "package": package, "ranges": ranges, "severity": severity,
                    "criticality": criticality, "windows": windows, "fix_by": fix_by,
                    "accepted_until": until,
                    "weight": 0 if until is not None else criticality * base_weight * (5 if day > fix_by else 1),
                }

    def summary(self, as_of=None, known=None):
        if as_of is None or as_of == self.day:
            return self.risk.summary()
        known = self.day if known is None else known
        result = self.history.summary(as_of)
        if known == as_of or (not self.late_effects and not self.late_flags):
            return result
        key = (as_of, known)
        if key in self.revised_summaries:
            return self.revised_summaries[key]
        for observed in range(as_of + 1, min(as_of + 14, known) + 1):
            corrections = self.late_effects.get(observed)
            if corrections is None or as_of not in corrections:
                continue
            count, overdue, exploited, risk = corrections[as_of]
            result["open_exposures"] += count
            result["overdue"] += overdue
            result["exploited_open"] += exploited
            result["risk"] += risk
        for correction in self.late_flags:
            if correction.since <= as_of < correction.received <= known:
                exploited, risk = correction.at(as_of)
                result["exploited_open"] += exploited
                result["risk"] += risk
        if len(self.revised_summaries) >= 128:
            self.revised_summaries.clear()
        self.revised_summaries[key] = result
        return result
