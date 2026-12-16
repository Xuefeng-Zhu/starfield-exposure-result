import json
import re

from versions import ECOSYSTEMS, version_key


class Fault(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.body = {"error": {"code": code, "message": message}}


def invalid(message):
    raise Fault(422, "validation_failed", message)


def missing():
    raise Fault(404, "not_found", "The requested record was not found.")


def conflict(code, message):
    raise Fault(409, code, message)


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            invalid(f"Duplicate field: {key}.")
        result[key] = value
    return result


def _invalid_constant(_value):
    invalid("Non-finite numbers are not JSON values.")


def decode(raw, *, journal_record=False):
    try:
        if journal_record:
            return json.loads(raw, parse_constant=_invalid_constant)
        return json.loads(raw, object_pairs_hook=_unique_fields, parse_constant=_invalid_constant)
    except (ValueError, RecursionError):
        invalid("A valid JSON body is required.")


def fields(value, required, optional=()):
    if not isinstance(value, dict):
        invalid("A JSON object is required.")
    if len(value) == len(required) and all(name in value for name in required):
        return
    if optional and len(value) == len(required) + len(optional):
        if all(name in value for name in required) and all(name in value for name in optional):
            return
    allowed = set(required).union(optional)
    unknown = sorted(value.keys() - allowed)
    absent = sorted(set(required) - value.keys())
    if unknown:
        invalid(f"Unexpected field: {unknown[0]}.")
    if absent:
        invalid(f"Missing field: {absent[0]}.")


def integer(value, name, minimum, maximum=None):
    if type(value) is not int or value < minimum or (maximum is not None and value > maximum):
        invalid(f"{name} is outside the allowed integer range.")


def array(value, name, minimum=0, maximum=None):
    if not isinstance(value, list) or len(value) < minimum or (maximum is not None and len(value) > maximum):
        invalid(f"{name} is outside the allowed list length.")


ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
PACKAGE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")


def matching(value, name, pattern):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        invalid(f"{name} has an invalid format.")


def record_id(value, field):
    matching(value, field, ID)


def package(value):
    matching(value, "package", PACKAGE)


def ecosystem(value):
    if value not in ECOSYSTEMS:
        invalid("ecosystem must be plain, wren, heron or crane.")


def package_key(record):
    return record.get("ecosystem", "plain"), record["package"]


def version(ecosystem, value):
    if not isinstance(value, str):
        invalid("version must be text.")
    try:
        return version_key(ecosystem, value)
    except ValueError:
        invalid(f"Invalid {ecosystem} version.")


def fix_delay(severity):
    if severity >= 90:
        return 7
    if severity >= 70:
        return 30
    if severity >= 40:
        return 90
    return 180


def ranges(ecosystem, value):
    array(value, "ranges", 1, 10)
    for interval in value:
        version_range(ecosystem, interval)


def version_range(ecosystem, interval):
    fields(interval, ("introduced", "fixed"))
    start, end = interval["introduced"], interval["fixed"]
    lower = None if start is None else version(ecosystem, start)
    upper = None if end is None else version(ecosystem, end)
    if lower is not None and upper is not None and lower >= upper:
        invalid("introduced must be older than fixed.")


def token(value):
    if not isinstance(value, str) or not value:
        invalid("A non-empty token is required.")


def windows(value):
    array(value, "windows", 1, 7)
    for weekday in value:
        integer(weekday, "weekday", 0, 6)
    if len(set(value)) != len(value):
        invalid("Maintenance weekdays must be distinct.")


def criticality(value):
    integer(value, "criticality", 1, 5)


def reset(value):
    fields(value, ("teams", "deployments", "feed_token", "scanner_token", "ops_token"))
    array(value["teams"], "teams")
    array(value["deployments"], "deployments")
    tokens = [value["feed_token"], value["scanner_token"], value["ops_token"]]
    teams = set()
    for team in value["teams"]:
        fields(team, ("team_id", "token"))
        record_id(team["team_id"], "team_id")
        if team["team_id"] in teams:
            invalid("Team IDs must be unique.")
        teams.add(team["team_id"])
        tokens.append(team["token"])
    for credential in tokens:
        token(credential)
    if len(set(tokens)) != len(tokens):
        invalid("Tokens must be unique.")
    deployments = set()
    for deployment in value["deployments"]:
        fields(deployment, ("deployment_id", "team_id", "criticality", "windows"))
        record_id(deployment["deployment_id"], "deployment_id")
        record_id(deployment["team_id"], "team_id")
        if deployment["deployment_id"] in deployments:
            invalid("Deployment IDs must be unique.")
        deployments.add(deployment["deployment_id"])
        if deployment["team_id"] not in teams:
            invalid("A deployment names an unlisted team.")
        criticality(deployment["criticality"])
        windows(deployment["windows"])


def release(value):
    fields(value, ("package", "version", "day"), ("ecosystem", "requires"))
    system = release_version(value)
    if "requires" in value:
        rules = value["requires"]
        array(rules, "requires", 0, 10)
        packages = {value["package"]}
        for rule in rules:
            fields(rule, ("package", "range"))
            package(rule["package"])
            if rule["package"] in packages:
                invalid("Requirements must name distinct other packages.")
            packages.add(rule["package"])
            version_range(system, rule["range"])


def yank(value):
    fields(value, ("package", "version", "day"), ("ecosystem",))
    release_version(value)


def release_version(value):
    system = value.get("ecosystem", "plain")
    ecosystem(system)
    package(value["package"])
    version(system, value["version"])
    return system


def advisory(value):
    fields(value, ("advisory_id", "package", "ranges", "severity", "likelihood", "day"), ("ecosystem",))
    record_id(value["advisory_id"], "advisory_id")
    package(value["package"])
    system = value.get("ecosystem", "plain")
    ecosystem(system)
    ranges(system, value["ranges"])
    integer(value["severity"], "severity", 0, 100)
    integer(value["likelihood"], "likelihood", 0, 1000)


def exploited(value):
    fields(value, ("day",), ("since",))
    if "since" in value:
        integer(value["day"], "day", 0)
        integer(value["since"], "since", 0, value["day"])


def amendment(value):
    fields(value, ("day",), ("ranges", "severity"))
    if "ranges" in value:
        array(value["ranges"], "ranges", 1, 10)
        for interval in value["ranges"]:
            fields(interval, ("introduced", "fixed"))
    if "severity" in value:
        integer(value["severity"], "severity", 0, 100)
    if "ranges" not in value and "severity" not in value:
        invalid("An amendment needs ranges or severity.")


def withdrawal(value):
    fields(value, ("day",))


def scan(value, *, releases=None):
    fields(value, ("day", "packages"))
    array(value["packages"], "packages")
    packages = {}
    for item in value["packages"]:
        if (
            not isinstance(item, dict) or "package" not in item or "version" not in item
            or (len(item) != 2 and not (len(item) == 3 and "ecosystem" in item))
        ):
            fields(item, ("package", "version"), ("ecosystem",))
        key = package_key(item)
        if releases is None:
            package(key[1])
            ecosystem(key[0])
            version(key[0], item["version"])
        else:
            if not isinstance(key[0], str) or not isinstance(key[1], str):
                invalid("The journal scan names an invalid package.")
            # A recorded release already vouches for the package grammar.
            published = releases.get(key)
            if published is None or version(key[0], item["version"]) not in published:
                invalid("The journal scan names an unreleased version.")
        if key in packages:
            invalid("A scan cannot list a package twice.")
        packages[key] = item["version"]
    return packages


def change(value):
    fields(value, ("day",), ("criticality", "windows"))
    if "criticality" in value:
        criticality(value["criticality"])
    if "windows" in value:
        windows(value["windows"])
    if "criticality" not in value and "windows" not in value:
        invalid("A change needs criticality or windows.")


def token_change(value):
    fields(value, ("token", "day"), ("role", "team_id"))
    if ("role" in value) == ("team_id" in value):
        invalid("Name one of role or team_id.")
    if "role" in value and value["role"] not in ("feed", "scanner"):
        invalid("role must be feed or scanner.")
    if "team_id" in value:
        record_id(value["team_id"], "team_id")
    token(value["token"])


def plan(value):
    fields(value, ("day", "slots"))
    integer(value["slots"], "slots", 0, 1000)


def freeze(value):
    fields(value, ("deployment_id", "from", "until", "day"))
    record_id(value["deployment_id"], "deployment_id")
    integer(value["day"], "day", 0)
    integer(value["from"], "from", value["day"])
    integer(value["until"], "until", value["from"])


def acceptance(value):
    fields(value, ("deployment_id", "advisory_id", "until", "day"))
    record_id(value["deployment_id"], "deployment_id")
    record_id(value["advisory_id"], "advisory_id")
    integer(value["day"], "day", 0)
    integer(value["until"], "until", value["day"])


VALIDATORS = {
    "release": release,
    "advisory": advisory,
    "exploited": exploited,
    "amendment": amendment,
    "withdrawal": withdrawal,
    "scan": scan,
    "change": change,
    "token_change": token_change,
    "plan": plan,
    "yank": yank,
    "freeze": freeze,
    "acceptance": acceptance,
}


def mutation(action, value, *, ecosystem=None):
    VALIDATORS[action](value)
    integer(value["day"], "day", 0)
    if action == "amendment" and "ranges" in value:
        ranges(ecosystem, value["ranges"])


def idempotency_key(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 200:
        invalid("Idempotency-Key must contain 1 to 200 characters.")
