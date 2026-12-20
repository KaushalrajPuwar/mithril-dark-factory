"""Wire formats, strict validation, and route permissions."""

import json
import re
from dataclasses import dataclass
from urllib.parse import parse_qsl, unquote

from .versions import ECOSYSTEMS, package_key, version_key


ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
PACKAGE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")

MESSAGES = {
    "validation_failed": "The request is invalid.",
    "unauthenticated": "A current bearer token is required.",
    "forbidden": "The caller cannot perform this operation.",
    "not_found": "The requested resource was not found.",
    "idempotency_key_reuse": "The key belongs to a different request.",
    "stale_time": "The day is earlier than the latest accepted day.",
    "token_taken": "The token has already been used.",
    "already_released": "That package version has already been released.",
    "already_exists": "That advisory already exists.",
    "already_exploited": "That advisory has already been flagged.",
    "before_publication": "The exploitation day precedes the publication.",
    "withdrawn": "That advisory has been withdrawn.",
    "not_exposed": "That deployment has no open exposure to the advisory.",
    "unknown_release": "The scan refers to an unreleased package version.",
    "already_yanked": "That package version has already been yanked.",
    "already_planned": "A plan already exists for that day.",
    "internal_error": "The service could not complete the request.",
}


class RequestError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code

    def response(self):
        return {"error": {"code": self.code, "message": MESSAGES[self.code]}}


def require(condition):
    if not condition:
        raise RequestError(422, "validation_failed")


def missing():
    raise RequestError(404, "not_found")


def conflict(code):
    raise RequestError(409, code)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def read_json(raw):
    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result)
            result[key] = value
        return result

    def reject_constant(_value):
        require(False)

    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_pairs, parse_constant=reject_constant)
    except (ValueError, RecursionError) as error:
        raise RequestError(422, "validation_failed") from error


def fields(value, required, optional=()):
    require(type(value) is dict)
    require(value.keys() >= set(required) and value.keys() <= set(required).union(optional))


def matches(value, pattern):
    return type(value) is str and pattern.fullmatch(value) is not None


def integer(value, lower, upper=None):
    require(type(value) is int and lower <= value and (upper is None or value <= upper))


def token(value):
    require(type(value) is str and value != "")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise RequestError(422, "validation_failed") from error


def valid_key(key):
    require(type(key) is str and 1 <= len(key) <= 200)


def windows(value):
    require(type(value) is list and 1 <= len(value) <= 7)
    for weekday in value:
        integer(weekday, 0, 6)
    require(len(set(value)) == len(value))


def validate_package(record):
    ecosystem, package = package_key(record)
    require(ecosystem in ECOSYSTEMS and matches(package, PACKAGE))
    return ecosystem, package


def validate_version(ecosystem, value):
    identity = version_key(ecosystem, value)
    require(identity is not None)
    return identity


def validate_reset(body):
    fields(body, ("teams", "deployments", "feed_token", "scanner_token", "ops_token"))
    require(type(body["teams"]) is list and type(body["deployments"]) is list)
    team_ids = set()
    deployment_ids = set()
    tokens = set()
    for key in ("feed_token", "scanner_token", "ops_token"):
        token(body[key])
        require(body[key] not in tokens)
        tokens.add(body[key])
    for team in body["teams"]:
        fields(team, ("team_id", "token"))
        team_id = team["team_id"]
        require(matches(team_id, ID) and team_id not in team_ids)
        token(team["token"])
        require(team["token"] not in tokens)
        team_ids.add(team_id)
        tokens.add(team["token"])
    for deployment in body["deployments"]:
        fields(deployment, ("deployment_id", "team_id", "criticality", "windows"))
        deployment_id = deployment["deployment_id"]
        require(matches(deployment_id, ID) and deployment_id not in deployment_ids)
        require(matches(deployment["team_id"], ID) and deployment["team_id"] in team_ids)
        integer(deployment["criticality"], 1, 5)
        windows(deployment["windows"])
        deployment_ids.add(deployment_id)


def validate_yank(body):
    fields(body, ("day", "package", "version"), ("ecosystem",))
    ecosystem, _ = validate_package(body)
    validate_version(ecosystem, body["version"])


def validate_range(ecosystem, bounds):
    fields(bounds, ("introduced", "fixed"))
    start = None if bounds["introduced"] is None else validate_version(ecosystem, bounds["introduced"])
    stop = None if bounds["fixed"] is None else validate_version(ecosystem, bounds["fixed"])
    require(start is None or stop is None or start < stop)


def validate_release(body):
    fields(body, ("day", "package", "version"), ("ecosystem", "requires"))
    ecosystem, name = validate_package(body)
    validate_version(ecosystem, body["version"])
    requirements = body.get("requires", [])
    require(type(requirements) is list and len(requirements) <= 10)
    seen = {name}
    for item in requirements:
        fields(item, ("package", "range"))
        target = item["package"]
        require(matches(target, PACKAGE) and target not in seen)
        validate_range(ecosystem, item["range"])
        seen.add(target)


def validate_advisory(body):
    fields(body, ("day", "advisory_id", "package", "ranges", "severity", "likelihood"), ("ecosystem",))
    require(matches(body["advisory_id"], ID))
    ecosystem, _ = validate_package(body)
    integer(body["severity"], 0, 100)
    integer(body["likelihood"], 0, 1000)
    validate_ranges(ecosystem, body["ranges"])


def validate_ranges(ecosystem, ranges):
    require(type(ranges) is list and 1 <= len(ranges) <= 10)
    for bounds in ranges:
        validate_range(ecosystem, bounds)


def validate_amendment(body, advisory):
    fields(body, ("day",), ("ranges", "severity"))
    require(len(body) >= 2)
    if "ranges" in body:
        validate_ranges(advisory.package[0], body["ranges"])
    if "severity" in body:
        integer(body["severity"], 0, 100)


def validate_withdrawal(body):
    fields(body, ("day",))


def validate_exploited(body):
    fields(body, ("day",), ("since",))
    if "since" in body:
        integer(body["day"], 0)
        integer(body["since"], 0, body["day"])


def validate_scan(body):
    fields(body, ("day", "packages"))
    require(type(body["packages"]) is list)
    packages = set()
    for entry in body["packages"]:
        fields(entry, ("package", "version"), ("ecosystem",))
        package = validate_package(entry)
        require(package not in packages)
        validate_version(package[0], entry["version"])
        packages.add(package)


def validate_change(body):
    fields(body, ("day",), ("criticality", "windows"))
    require(len(body) >= 2)
    if "criticality" in body:
        integer(body["criticality"], 1, 5)
    if "windows" in body:
        windows(body["windows"])


def validate_rotation(body):
    fields(body, ("day", "token"), ("role", "team_id"))
    require(len(body) == 3)
    token(body["token"])
    if "role" in body:
        require(body["role"] in ("feed", "scanner"))
    else:
        require(matches(body["team_id"], ID))


def validate_plan(body):
    fields(body, ("day", "slots"))
    integer(body["slots"], 0, 1000)


def validate_freeze(body):
    fields(body, ("day", "deployment_id", "from", "until"))
    require(matches(body["deployment_id"], ID))
    integer(body["day"], 0)
    integer(body["from"], body["day"])
    integer(body["until"], body["from"])


def validate_acceptance(body):
    fields(body, ("day", "deployment_id", "advisory_id", "until"))
    require(matches(body["deployment_id"], ID) and matches(body["advisory_id"], ID))
    integer(body["day"], 0)
    integer(body["until"], body["day"])


@dataclass(frozen=True, slots=True)
class Route:
    operation: str
    roles: tuple
    identifier: str | None = None
    validate: object = None


ROUTES = {
    ("POST", "/releases"): Route("release", ("feed",), validate=validate_release),
    ("POST", "/yanks"): Route("yank", ("feed",), validate=validate_yank),
    ("POST", "/freezes"): Route("freeze", ("ops", "team"), validate=validate_freeze),
    ("POST", "/acceptances"): Route("accept_risk", ("ops", "team"), validate=validate_acceptance),
    ("POST", "/advisories"): Route("advisory", ("feed",), validate=validate_advisory),
    ("POST", "/tokens"): Route("rotate", ("ops",), validate=validate_rotation),
    ("POST", "/plans"): Route("plan", ("ops",), validate=validate_plan),
    ("GET", "/summary"): Route("summary", ("ops",)),
    ("GET", "/exposures"): Route("exposures", ("ops", "team")),
    ("GET", "/advisories/*"): Route("get_advisory", ("ops",), "advisory"),
    ("POST", "/advisories/*/exploited"): Route("exploited", ("feed",), "advisory", validate_exploited),
    ("POST", "/advisories/*/amendments"): Route("amend", ("feed",), "advisory", validate_amendment),
    ("POST", "/advisories/*/withdrawal"): Route("withdraw", ("feed",), "advisory", validate_withdrawal),
    ("GET", "/deployments/*"): Route("get_deployment", ("ops", "team"), "deployment"),
    ("POST", "/deployments/*/scans"): Route("scan", ("scanner",), "deployment", validate_scan),
    ("POST", "/deployments/*/changes"): Route("change", ("ops",), "deployment", validate_change),
}


def resolve(method, path):
    route = ROUTES.get((method, path))
    if route is not None and route.identifier is None:
        return route, None
    parts = path.split("/")
    if len(parts) in (3, 4) and parts[1] in ("advisories", "deployments") and parts[2]:
        identifier, parts[2] = unquote(parts[2], errors="replace"), "*"
        route = ROUTES.get((method, "/".join(parts)))
        if route:
            return route, identifier
    missing()


def validate_write(route, body, subject):
    if route.operation == "amend":
        route.validate(body, subject)
    else:
        route.validate(body)
    integer(body["day"], 0)


def query_pairs(query):
    try:
        return parse_qsl(query, keep_blank_values=True, errors="strict")
    except UnicodeError as error:
        raise RequestError(422, "validation_failed") from error


def historical_day(raw, floor, latest):
    if raw is None:
        return latest
    require(re.fullmatch(r"[0-9]+", raw) is not None)
    digits = raw.lstrip("0") or "0"
    maximum = str(latest)
    require((len(digits), digits) <= (len(maximum), maximum))
    day = int(digits)
    require(day >= floor)
    return day


def historical_query(query, floor, latest):
    pairs = query_pairs(query)
    require(len(pairs) <= 1 and all(key == "as_of" for key, _ in pairs))
    return historical_day(pairs[0][1] if pairs else None, floor, latest)


def fleet_days(pairs, values, floor, latest, known_floor):
    require(sum(key == "as_of" for key, _ in pairs) <= 1)
    day = historical_day(values.get("as_of"), floor, latest)
    require(sum(key == "known" for key, _ in pairs) <= 1)
    if "known" not in values:
        return day, None
    require("as_of" in values)
    return day, historical_day(values["known"], max(day, known_floor), latest)


def summary_query(query, floor, latest, known_floor):
    pairs = query_pairs(query)
    require(all(key in ("as_of", "known") for key, _ in pairs))
    return fleet_days(pairs, dict(pairs), floor, latest, known_floor)


def exposure_query(query, visible, floor, latest, known_floor):
    pairs = query_pairs(query)
    values = dict(pairs)
    deployment_id = values.get("deployment_id")
    if deployment_id is not None:
        visible(deployment_id)
    filters = [key for key, _ in pairs if key not in ("as_of", "known")]
    require(len(filters) == len(set(filters)) and set(filters) <= {"deployment_id", "limit", "after", "ecosystem"})
    ecosystem = values.get("ecosystem")
    require(ecosystem is None or ecosystem in ECOSYSTEMS)
    raw_limit = values.get("limit", "100")
    require(re.fullmatch(r"[0-9]+", raw_limit) is not None)
    digits = raw_limit.lstrip("0")
    require(1 <= len(digits) <= 3)
    limit = int(digits)
    integer(limit, 1, 500)
    after = tuple(values["after"].split("/")) if "after" in values else ("", "")
    require("after" not in values or len(after) == 2 and all(matches(part, ID) for part in after))
    return deployment_id, limit, after, ecosystem, *fleet_days(pairs, values, floor, latest, known_floor)
