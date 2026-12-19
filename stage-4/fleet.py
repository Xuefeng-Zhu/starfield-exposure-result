"""Current fleet projection. Replaying the journal never runs the planner."""
from bisect import insort
from collections import defaultdict
from urllib.parse import parse_qs
import re

import policy
from history import Timeline, read_day, read_dates, roots
from observations import Observations, mask_at
from risk import Weights, delay, flagged
from contract import require, identifier, Error
from versions import key, ECOSYSTEMS


def identity(row):
    return row.get("ecosystem", "plain"), row["package"]


def release_key(row):
    eco, name = identity(row)
    return eco, name, key(eco, row["version"])


def found(ok):
    require(ok, 404, "not_found")


class Fleet:
    def __init__(self, reset=None):
        self.day = 0
        self.floor = 0
        self.requires = {}
        self.known_floor = 0
        self.sequence = 0
        self.records = {}
        self.observations = {}
        self.bits = {}
        self.ids = []
        self.ecosystems = defaultdict(int)
        self.severities = {}
        self.reported = {}
        self.revisions = []
        self.acceptances = defaultdict(dict)
        self.advisory_ids = defaultdict(list)
        self.tokens = {}
        self.callers = {}
        self.used = set()
        self.deployments = {}
        self.releases = {}
        self.published = {}
        self.yanked = set()
        self.freezes = defaultdict(list)
        self.advisories = {}
        self.by_package = defaultdict(dict)
        self.planned = set()
        if reset is not None:
            for role in ("feed", "scanner", "ops"):
                self.rotate((role, None), reset[role + "_token"])
            for team in reset["teams"]:
                self.rotate(("team", team["team_id"]), team["token"])
            for d in reset["deployments"]:
                dep = d["deployment_id"]
                self.deployments[dep] = dict(d, packages=[], last_scan_day=None)
                self.records[dep] = Timeline(d)
                self.observations[dep] = Observations()

    def rotate(self, caller, token):
        if caller in self.tokens:
            del self.callers[self.tokens[caller]]
        self.tokens[caller] = token
        self.callers[token] = caller
        self.used.add(token)

    def visible(self, dep, team):
        return dep in self.deployments and (team is None or self.deployments[dep]["team_id"] == team)

    def scan(self, dep, packages, day):
        running = {identity(p): p["version"] for p in packages}
        mask = mask_at(running, self.by_package, day)
        series = self.observations[dep]
        series.scan(day, self.sequence, running, mask, self.day, self.revisions)
        self.deployments[dep] = self.record(dep, max(day, self.day))

    def record(self, dep, day):
        state = self.observations[dep].at(day, max(day, self.day))
        packages = [dict(ecosystem=p[0], package=p[1], version=v)
                    for p, v in sorted(state.running.items())]
        return dict(self.records[dep].at(day), packages=packages, last_scan_day=state.scan_day)

    def publish(self, b):
        aid, pkg = b["advisory_id"], identity(b)
        a = dict(b, ecosystem=pkg[0], exploited_day=None, amended_day=None, withdrawn_day=None)
        a["published_day"] = a.pop("day")
        bit = self.bits[aid] = 1 << len(self.ids)
        self.ids.append(aid)
        self.ecosystems[pkg[0]] |= bit
        self.ecosystems[None] |= bit
        self.by_package[pkg][bit] = Timeline(())
        self.severities[aid] = Timeline(0)
        insort(self.advisory_ids[None], aid)
        insort(self.advisory_ids[pkg[0]], aid)
        self.revise(a, b["day"])
        return a

    def revise(self, a, day):
        aid, pkg = a["advisory_id"], identity(a)
        bit = self.bits[aid]
        self.advisories[aid] = a
        self.severities[aid].record(day, a["severity"])
        ranges = [(key(pkg[0], r["introduced"]) if r["introduced"] else None,
                   key(pkg[0], r["fixed"]) if r["fixed"] else None) for r in a["ranges"]]
        if a["withdrawn_day"] is not None:
            ranges = []
        self.by_package[pkg][bit].record(day, ranges)
        event = pkg, bit, ranges
        self.revisions.append((day, self.sequence, event))
        for series in self.observations.values():
            series.revise(day, *event)

    def update(self, action, aid, b):
        a = self.advisories[aid].copy()
        day = b["day"]
        require(a["withdrawn_day"] is None, 409, "withdrawn")
        if action == "exploited":
            since = b.get("since", day)
            require(since >= a["published_day"], 409, "before_publication")
            require(a["exploited_day"] is None, 409, "already_exploited")
            a["exploited_day"] = since
            self.reported[aid] = day
            self.advisories[aid] = a
        else:
            if action == "withdrawal":
                a["withdrawn_day"] = day
            else:
                a.update({k: v for k, v in b.items() if k != "day"})
                a["amended_day"] = day
            self.revise(a, day)
        return a

    def accepted(self, day):
        return {(dep, aid): end for dep, entries in self.acceptances.items()
                for aid, line in entries.items() if (end := line.at(day)) >= day}

    def deadlines(self):
        deadlines = {}
        delays = [delay(self.advisories[aid]["severity"]) for aid in self.ids]
        for dep, series in self.observations.items():
            for day, mask in series.current.opened.items():
                while mask:
                    bit = mask & -mask
                    i = bit.bit_length() - 1
                    deadlines[dep, self.ids[i]] = day + delays[i]
                    mask ^= bit
        return deadlines

    def execute(self, action, obj, b, saved=None, team=None):
        day = b["day"]
        earliest = max(self.known_floor, self.day - 14) if action == "scans" else self.day
        require(day >= earliest, 409, "stale_time")
        self.sequence += 1
        if action == "tokens":
            who = b.get("role", "team"), b.get("team_id")
            found(who in self.tokens)
            require(b["token"] not in self.used, 409, "token_taken")
            self.rotate(who, b["token"])
            response = 200, {"token": {k: v for k, v in b.items() if k != "token"}}
        elif action == "releases":
            pkg = identity(b)
            canonical = release_key(b)
            require(canonical not in self.published, 409, "already_released")
            self.published[canonical] = b["version"]
            insort(self.releases.setdefault(pkg, []), b["version"], key=lambda v: key(pkg[0], v))
            needs = b.get("requires", [])
            self.requires[(*pkg, b["version"])] = needs
            response = 201, {"release": dict(b, ecosystem=pkg[0], requires=needs)}
        elif action == "yanks":
            released = self.published.get(release_key(b))
            require(released is not None, 409, "unknown_release")
            pkg = identity(b)
            target = (*pkg, released)
            require(target not in self.yanked, 409, "already_yanked")
            self.yanked.add(target)
            response = 200, {"yank": dict(b, ecosystem=pkg[0], version=released)}
        elif action == "freezes":
            dep = b["deployment_id"]
            found(self.visible(dep, team))
            self.freezes[dep].append((b["from"], b["until"]))
            response = 201, {"freeze": b}
        elif action == "advisories":
            require(b["advisory_id"] not in self.advisories, 409, "already_exists")
            response = 201, {"advisory": self.publish(b)}
        elif action in ("exploited", "amendments", "withdrawal"):
            response = 200, {"advisory": self.update(action, obj, b)}
        elif action == "acceptances":
            dep, aid = b["deployment_id"], b["advisory_id"]
            found(self.visible(dep, team))
            require(self.bits.get(aid, 0) & self.observations[dep].current.mask, 409, "not_exposed")
            line = self.acceptances[dep].setdefault(aid, Timeline(-1))
            line.record(day, max(line.at(day), b["until"]))
            response = 201, {"acceptance": {"deployment_id": dep, "advisory_id": aid,
                                             "from": day, "until": b["until"]}}
        elif action == "scans":
            require(all(release_key(p) in self.published for p in b["packages"]),
                    409, "unknown_release")
            self.scan(obj, b["packages"], day)
            response = 200, {"deployment": self.deployments[obj]}
        elif action == "changes":
            changes = {k: v for k, v in b.items() if k != "day"}
            self.deployments[obj] = dict(self.deployments[obj], **changes)
            settings = self.records[obj]
            settings.record(day, dict(settings.at(day), **changes))
            response = 200, {"deployment": self.deployments[obj]}
        elif action == "plans":
            require(day not in self.planned, 409, "already_planned")
            if saved is None:
                frozen = {dep for dep, periods in self.freezes.items()
                          if any(lo <= day <= hi for lo, hi in periods)}
                active = {aid: a for aid, a in self.advisories.items() if a["withdrawn_day"] is None}
                upgrades = policy.choose(day, b["slots"], self.deployments, self.releases,
                                         active, self.deadlines(), self.yanked, frozen,
                                         self.requires, self.accepted(day))
                response = 201, {"plan": dict(b, upgrades=upgrades)}
            else:
                response = saved
            self.planned.add(day)
        else:
            raise Error(404, "not_found")
        self.day = max(self.day, day)
        return response

    def deployment(self, dep, query=""):
        day = read_day(query, self.floor, self.day)
        return self.record(dep, day)

    def totals(self, query=""):
        params = parse_qs(query, keep_blank_values=True)
        day, known = read_dates(params, self.floor, self.known_floor, self.day)
        weights = Weights(day, known, self.advisories, self.severities, self.bits, self.reported)
        for dep, series in self.observations.items():
            state = series.at(day, known)
            if state.mask:
                accepted = sum(self.bits[aid] for aid, line in self.acceptances.get(dep, {}).items()
                               if line.at(day) >= day)
                weights.add(state, self.records[dep].at(day)["criticality"], accepted)
        return weights.totals()

    def page(self, team, query):
        params = parse_qs(query, keep_blank_values=True)
        require(all(len(v) == 1 for k, v in params.items() if k not in ("as_of", "known")))
        target = params.get("deployment_id", [None])[0]
        if target is not None:
            found(self.visible(target, team))
        eco = params.get("ecosystem", [None])[0]
        require(eco is None or eco in ECOSYSTEMS)
        limit = params.get("limit", ["100"])[0]
        require(re.fullmatch("[0-9]+", limit) and 1 <= int(limit) <= 500)
        rows = []
        after = ("", "")
        if "after" in params:
            after = tuple(params["after"][0].split("/"))
            require(len(after) == 2)
            for value in after:
                identifier(value)
        day, known = read_dates(params, self.floor, self.known_floor, self.day)
        eligible = self.advisory_ids.get(eco, ())
        for dep in sorted(self.deployments):
            if dep < after[0] or (target is not None and dep != target) or not self.visible(dep, team):
                continue
            state = self.observations[dep].at(day, known)
            mask = state.mask & self.ecosystems.get(eco, 0)
            if not mask:
                continue
            via = None
            for aid in eligible:
                bit = self.bits[aid]
                if not bit & mask or (dep, aid) <= after:
                    continue
                if len(rows) == int(limit):
                    return dict(exposures=rows, has_more=True)
                if via is None:
                    via = roots(state.running, self.published, self.requires)
                a = self.advisories[aid]
                pkg = identity(a)
                opened = state.start(bit)
                fix = opened + delay(self.severities[aid].at(day))
                line = self.acceptances.get(dep, {}).get(aid)
                until = line.at(day) if line else -1
                rows.append(dict(deployment_id=dep, advisory_id=aid, ecosystem=pkg[0], package=pkg[1],
                                 version=state.running[pkg], via=via[pkg], opened_day=opened,
                                 fix_by=fix, exploited=flagged(a, day, known, self.reported),
                                 accepted_until=until if until >= day else None,
                                 overdue=day > fix and until < day))
        return dict(exposures=rows, has_more=False)
