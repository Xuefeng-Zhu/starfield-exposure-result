"""Input contracts. These checks never depend on fleet state."""

import json
import re
from versions import ECOSYSTEMS, version_key


class Refusal(Exception):
    def __init__(self, status=422, code="validation_failed", message=None):
        self.status = status
        self.body = {"error": {"code": code, "message": message or code.replace("_", " ")}}


def require(condition, *error):
    if not condition:
        raise Refusal(*error)


def distinct_fields(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def parse(raw):
    try:
        return json.loads(raw.decode("utf8"), object_pairs_hook=distinct_fields,
                          parse_constant=lambda _: require(False))
    except (ValueError, RecursionError):
        raise Refusal() from None


def fields(obj, required, optional=""):
    require(type(obj) is dict and
            set(required.split()) <= obj.keys() <= set(required.split() + optional.split()))


def integer(number, low=0, high=None):
    require(type(number) is int and number >= low and (high is None or number <= high))


def identifier(value):
    require(type(value) is str and re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", value))


def package(value):
    require(type(value) is str and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", value))


def token(value):
    require(type(value) is str and value and not re.search(r"[\ud800-\udfff]", value))


def package_id(item):
    ecosystem = item.get("ecosystem", "plain")
    require(ecosystem in ECOSYSTEMS)
    package(item["package"])
    return ecosystem, item["package"]


def version(ecosystem, value):
    try:
        return version_key(ecosystem, value)
    except ValueError:
        raise Refusal() from None


def settings(body):
    if "criticality" in body:
        integer(body["criticality"], 1, 5)
    if "windows" in body:
        windows = body["windows"]
        require(type(windows) is list and 1 <= len(windows) <= 7)
        for item in windows:
            integer(item, 0, 6)
        require(len(windows) == len(set(windows)))


def reset(body):
    fields(body, "teams deployments feed_token scanner_token ops_token")
    require(type(body["teams"]) is list and type(body["deployments"]) is list)
    tokens = [body[key] for key in ("feed_token", "scanner_token", "ops_token")]
    teams = set()
    for team in body["teams"]:
        fields(team, "team_id token")
        identifier(team["team_id"])
        require(team["team_id"] not in teams)
        teams.add(team["team_id"])
        tokens.append(team["token"])
    for value in tokens:
        token(value)
    require(len(set(tokens)) == len(tokens))
    ids = set()
    for dep in body["deployments"]:
        fields(dep, "deployment_id team_id criticality windows")
        identifier(dep["deployment_id"])
        identifier(dep["team_id"])
        require(dep["deployment_id"] not in ids and dep["team_id"] in teams)
        ids.add(dep["deployment_id"])
        settings(dep)


def interval(eco, value):
    fields(value, "introduced fixed")
    start, stop = value["introduced"], value["fixed"]
    if start is not None:
        start = version(eco, start)
    if stop is not None:
        stop = version(eco, stop)
    if start is not None and stop is not None:
        require(start < stop)


def requirements(eco, body):
    items = body.get("requires", [])
    require(type(items) is list and len(items) <= 10)
    seen = {body["package"]}
    for item in items:
        fields(item, "package range")
        package(item["package"])
        require(item["package"] not in seen)
        seen.add(item["package"])
        interval(eco, item["range"])


def advisory(body):
    identifier(body["advisory_id"])
    eco, _ = package_id(body)
    integer(body["severity"], 0, 100)
    integer(body["likelihood"], 0, 1000)
    ranges(eco, body)


def ranges(eco, body):
    require(type(body["ranges"]) is list and 1 <= len(body["ranges"]) <= 10)
    for item in body["ranges"]:
        interval(eco, item)


def mutation(action, body, ecosystem=None):
    fields_required = {
        "tokens": "token", "releases": "package version", "plans": "slots",
        "yanks": "package version", "freezes": "deployment_id from until",
        "amendments": "", "withdrawal": "", "acceptances": "deployment_id advisory_id until",
        "advisories": "advisory_id package severity likelihood ranges",
        "scans": "packages", "changes": "", "exploited": "",
    }
    optional = {"tokens": "role team_id", "changes": "criticality windows",
                "amendments": "ranges severity", "exploited": "since",
                "releases": "ecosystem requires", "advisories": "ecosystem", "yanks": "ecosystem"}
    fields(body, "day " + fields_required[action], optional.get(action, ""))
    integer(body["day"])
    if action == "tokens":
        token(body["token"])
        require(("role" in body) != ("team_id" in body))
        if "role" in body:
            require(body["role"] in ("feed", "scanner"))
        else:
            identifier(body["team_id"])
    elif action == "plans":
        integer(body["slots"], 0, 1000)
    elif action in ("releases", "yanks"):
        eco, _ = package_id(body)
        version(eco, body["version"])
        if action == "releases":
            requirements(eco, body)
    elif action == "freezes":
        identifier(body["deployment_id"])
        integer(body["from"], body["day"])
        integer(body["until"], body["from"])
    elif action == "advisories":
        advisory(body)
    elif action == "amendments":
        require(len(body) > 1)
        if "severity" in body:
            integer(body["severity"], 0, 100)
        if "ranges" in body:
            ranges(ecosystem, body)
    elif action == "exploited" and "since" in body:
        integer(body["since"], 0, body["day"])
    elif action == "acceptances":
        identifier(body["deployment_id"])
        identifier(body["advisory_id"])
        integer(body["until"], body["day"])
    elif action == "scans":
        require(type(body["packages"]) is list)
        names = set()
        for item in body["packages"]:
            fields(item, "package version", "ecosystem")
            identity = package_id(item)
            version(identity[0], item["version"])
            require(identity not in names)
            names.add(identity)
    elif action == "changes":
        require(len(body) > 1)
        settings(body)


def pagination(params):
    limit = params.get("limit", "100")
    require(re.fullmatch(r"[0-9]+", limit))
    digits = limit.lstrip("0") or "0"
    require(len(digits) <= 3 and 1 <= int(digits) <= 500)
    after = ("", "")
    if "after" in params:
        after = tuple(params["after"].split("/"))
        require(len(after) == 2)
        for value in after:
            identifier(value)
    return int(digits), after
