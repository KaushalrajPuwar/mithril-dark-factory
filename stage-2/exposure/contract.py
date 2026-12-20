"""Wire formats, strict validation, and route permissions."""

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import parse_qsl, unquote


ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
PACKAGE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
VERSION = re.compile(r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}")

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
    "unknown_release": "The scan refers to an unreleased package version.",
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


@lru_cache(maxsize=8192)
def version_number(value):
    major, minor, patch = value.split(".")
    return int(major), int(minor), int(patch)


@lru_cache(maxsize=8192)
def version_text(value):
    major, minor, patch = value
    return f"{major}.{minor}.{patch}"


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


def validate_release(body):
    fields(body, ("day", "package", "version"))
    require(matches(body["package"], PACKAGE) and matches(body["version"], VERSION))


def validate_advisory(body):
    fields(body, ("day", "advisory_id", "package", "ranges", "severity", "likelihood"))
    require(matches(body["advisory_id"], ID) and matches(body["package"], PACKAGE))
    integer(body["severity"], 0, 100)
    integer(body["likelihood"], 0, 1000)
    ranges = body["ranges"]
    require(type(ranges) is list and 1 <= len(ranges) <= 10)
    for bounds in ranges:
        fields(bounds, ("introduced", "fixed"))
        start, stop = bounds["introduced"], bounds["fixed"]
        require(start is None or matches(start, VERSION))
        require(stop is None or matches(stop, VERSION))
        require(start is None or stop is None or version_number(start) < version_number(stop))


def validate_exploited(body):
    fields(body, ("day",))


def validate_scan(body):
    fields(body, ("day", "packages"))
    require(type(body["packages"]) is list)
    packages = set()
    for entry in body["packages"]:
        fields(entry, ("package", "version"))
        name = entry["package"]
        require(matches(name, PACKAGE) and name not in packages)
        require(matches(entry["version"], VERSION))
        packages.add(name)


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


@dataclass(frozen=True, slots=True)
class Route:
    operation: str
    roles: tuple
    identifier: str | None = None
    validate: object = None


ROUTES = {
    ("POST", "/releases"): Route("release", ("feed",), validate=validate_release),
    ("POST", "/advisories"): Route("advisory", ("feed",), validate=validate_advisory),
    ("POST", "/tokens"): Route("rotate", ("ops",), validate=validate_rotation),
    ("POST", "/plans"): Route("plan", ("ops",), validate=validate_plan),
    ("GET", "/summary"): Route("summary", ("ops",)),
    ("GET", "/exposures"): Route("exposures", ("ops", "team")),
    ("GET", "/advisories/*"): Route("get_advisory", ("ops",), "advisory"),
    ("POST", "/advisories/*/exploited"): Route("exploited", ("feed",), "advisory", validate_exploited),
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


def validate_write(route, body):
    route.validate(body)
    integer(body["day"], 0)


def exposure_query(query, visible):
    try:
        pairs = parse_qsl(query, keep_blank_values=True, errors="strict")
    except UnicodeError as error:
        raise RequestError(422, "validation_failed") from error
    values = dict(pairs)
    deployment_id = values.get("deployment_id")
    if deployment_id is not None:
        visible(deployment_id)
    require(len(values) == len(pairs) and values.keys() <= {"deployment_id", "limit", "after"})
    raw_limit = values.get("limit", "100")
    require(re.fullmatch(r"[0-9]+", raw_limit) is not None)
    digits = raw_limit.lstrip("0")
    require(1 <= len(digits) <= 3)
    limit = int(digits)
    integer(limit, 1, 500)
    after = tuple(values["after"].split("/")) if "after" in values else ("", "")
    require("after" not in values or len(after) == 2 and all(matches(part, ID) for part in after))
    return deployment_id, limit, after
