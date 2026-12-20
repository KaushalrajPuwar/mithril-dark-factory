"""Request sequencing, durable retries, and state restoration."""

import json
from collections import defaultdict
from dataclasses import dataclass
from threading import RLock

from .contract import (
    ID, RequestError, canonical, conflict, exposure_query, fields, historical_query, matches,
    query_pairs, read_json, require, resolve, summary_query, valid_key, validate_package,
    validate_reset, validate_version, validate_write,
)
from .domain import State
from .dependencies import DeploymentOptions, has_closing_extension, slot_key
from .journal import LEGACY_FORMAT, Journal, unpack
from .planner import plan_upgrades


@dataclass(frozen=True, slots=True)
class Completed:
    path: str
    body: str
    status: int
    payload: dict


def validate_saved_upgrades(state, day, slots, upgrades):
    require(type(upgrades) is list and (slots > 0 or not upgrades))
    selected = defaultdict(dict)
    paid = set()
    for upgrade in upgrades:
        fields(upgrade, ("deployment_id", "ecosystem", "package", "version"))
        deployment_id = upgrade["deployment_id"]
        require(matches(deployment_id, ID))
        package = validate_package(upgrade)
        target = validate_version(package[0], upgrade["version"])
        deployment = state.deployments.get(deployment_id)
        require(package not in selected[deployment_id] and deployment is not None and deployment.eligible(day))
        current = deployment.packages.get(package)
        require(current is not None and target > current.identity)
        released_text = state.release_text.get(package, {}).get(target)
        require(upgrade["version"] == released_text and target not in state.yanked.get(package, ()))
        selected[deployment_id][package] = target
        paid.add(slot_key(deployment_id, package, target))
        require(len(paid) <= slots)
    for deployment_id, changes in selected.items():
        options = DeploymentOptions(state, state.deployments[deployment_id])
        require(options.first_violation(changes) is None)
    remaining = slots - len(paid)
    if remaining:
        require(not has_closing_extension(state, day, selected, paid, remaining))


def saved_plan(payload, verify, legacy):
    def choose(state, day, slots):
        if verify:
            fields(payload, ("plan",))
            fields(payload["plan"], ("day", "slots", "upgrades"))
        upgrades = payload["plan"]["upgrades"]
        if legacy:
            if verify:
                require(type(upgrades) is list)
                for upgrade in upgrades:
                    fields(upgrade, ("deployment_id", "package", "version"))
            upgrades = [dict(upgrade, ecosystem="plain") for upgrade in upgrades]
        if verify:
            validate_saved_upgrades(state, day, slots, upgrades)
        return upgrades

    return choose


def request_subject(state, route, identifier, team):
    if route.identifier == "deployment":
        return state.deployment(identifier, team)
    if route.identifier == "advisory":
        return state.advisory(identifier)
    if route.operation in ("freeze", "accept_risk"):
        return team
    return None


MUTATIONS = {
    "release": State.release,
    "yank": State.yank,
    "freeze": State.freeze,
    "advisory": State.publish,
    "amend": State.amend,
    "withdraw": State.withdraw,
    "accept_risk": State.accept_risk,
    "exploited": State.exploit,
    "scan": State.scan,
    "change": State.change,
    "rotate": State.rotate,
}


def prepare_write(state, route, subject, body, choose=plan_upgrades, *, pre_stage_four=False):
    try:
        earliest = state.day
        if route.operation == "scan" and not pre_stage_four:
            earliest = max(state.day - 14, state.legacy_watermark)
        if body["day"] < earliest:
            conflict("stale_time")
        if route.operation == "plan":
            return state.plan(body, choose)
        return MUTATIONS[route.operation](state, subject, body)
    except RequestError as error:
        if error.status == 422:
            raise
        return error.status, error.response(), None


def legacy_response(value):
    if type(value) is dict:
        return {key: legacy_response(item) for key, item in value.items() if key != "ecosystem"}
    if type(value) is list:
        return [legacy_response(item) for item in value]
    return value


def validate_legacy_body(route, body):
    require(route.operation not in ("yank", "freeze") and "ecosystem" not in body)
    if route.operation == "scan":
        require(all("ecosystem" not in item for item in body["packages"]))


class Service:
    def __init__(self, database):
        self.lock = RLock()
        self.journal = Journal(database)
        legacy_events, restrict_history, pre_stage_four_events = self.journal.boundary()
        self.state, self.completed = self._restore(
            self.journal.initial(), (json.loads(entry) for (entry,) in self.journal.entries()),
            verify=False, legacy_events=legacy_events, restrict_history=restrict_history,
            pre_stage_four_events=pre_stage_four_events,
        )

    @staticmethod
    def _restore(initial, events, *, verify, legacy_events, restrict_history, pre_stage_four_events,
                 legacy_only=False):
        if verify and initial is not None:
            validate_reset(initial)
        state = State(initial)
        completed = {}
        saw_native = False
        for position, entry in enumerate(events, start=1):
            if verify:
                require(type(entry) is list and len(entry) == 6)
            writer, key, path, body, original_status, original_payload = entry
            legacy = type(writer) is str
            if legacy:
                if verify:
                    require(position <= legacy_events and not saw_native and writer in ("feed", "ops", "scanner"))
                caller = writer, None
            else:
                if verify:
                    require(not legacy_only and type(writer) is list and len(writer) == 2)
                    role, team = writer
                    require(
                        (role in ("feed", "ops", "scanner") and team is None)
                        or (role == "team" and matches(team, ID))
                    )
                caller = tuple(writer)
                saw_native = True
            role, team = caller
            if verify:
                require(caller in state.callers)
                valid_key(key)
                require(type(path) is str)
            cache_key = caller, key
            if verify:
                require(cache_key not in completed)
            route, identifier = resolve("POST", path)
            pre_stage_four = position <= pre_stage_four_events
            if verify:
                require(role in route.roles and route.validate is not None)
                if pre_stage_four:
                    require(route.operation not in ("amend", "withdraw", "accept_risk"))
                    if route.operation == "exploited":
                        require(type(body) is dict and "since" not in body)
            subject = request_subject(state, route, identifier, team)
            if verify:
                validate_write(route, body, subject)
                if position <= legacy_events and route.operation == "release":
                    require("requires" not in body)
                if legacy:
                    validate_legacy_body(route, body)
            status, payload, apply = prepare_write(
                state, route, subject, body, saved_plan(original_payload, verify, legacy),
                pre_stage_four=pre_stage_four,
            )
            if verify:
                require(type(original_status) is int and status == original_status)
                if position <= legacy_events and route.operation == "release" and status == 201:
                    del payload["release"]["requires"]
                if pre_stage_four and route.operation in ("advisory", "exploited") and apply is not None:
                    del payload["advisory"]["amended_day"]
                    del payload["advisory"]["withdrawn_day"]
                if legacy:
                    payload = legacy_response(payload)
                require(canonical(payload) == canonical(original_payload))
            if apply is not None:
                state.accept(body["day"], apply)
            if restrict_history and position == legacy_events:
                state.history_floor = state.day
            if position == pre_stage_four_events:
                state.legacy_watermark = state.day
            completed[cache_key] = Completed(path, canonical(body), original_status, original_payload)
        return state, completed

    def close(self):
        with self.lock:
            self.journal.close()

    def handle(self, method, path, query="", authorization=None, key=None, raw=b""):
        try:
            return self._handle(method, path, query, authorization, key, raw)
        except RequestError as error:
            return error.status, error.response()

    def _handle(self, method, path, query, authorization, key, raw):
        if method == "GET" and path == "/health":
            return 200, {"status": "ok"}
        if method == "GET" and path == "/_test/export":
            with self.lock:
                return 200, self.journal.export()
        if method == "POST" and path == "/_test/reset":
            initial = read_json(raw)
            validate_reset(initial)
            state = State(initial)
            with self.lock:
                self.journal.replace(initial, ())
                self.state, self.completed = state, {}
            return 204, None
        if method == "POST" and path == "/_test/import":
            return self._import(raw)

        with self.lock:
            scheme, _, token = (authorization or "").partition(" ")
            caller = self.state.tokens.get(token) if scheme.lower() == "bearer" else None
            if caller is None:
                raise RequestError(401, "unauthenticated")
            role, team = caller
            route, identifier = resolve(method, path)
            if role not in route.roles:
                raise RequestError(403, "forbidden")
            subject = request_subject(self.state, route, identifier, team)
            if route.validate is None:
                return 200, self._read(route, subject, query, team)
            body = read_json(raw)
            validate_write(route, body, subject)
            valid_key(key)
            return self._write(route, subject, caller, path, key, body)

    def _read(self, route, subject, query, team):
        if route.operation == "get_advisory":
            require(all(key != "known" for key, _ in query_pairs(query)))
            return {"advisory": subject.record()}
        state = self.state
        if route.operation == "exposures":
            arguments = exposure_query(query, lambda identifier: state.deployment(identifier, team),
                                       state.history_floor, state.day, state.legacy_watermark)
            return state.exposures(team, *arguments)
        if route.operation == "get_deployment":
            day = historical_query(query, state.history_floor, state.day)
            return {"deployment": state.deployment_at(subject, day).record()}
        return state.summary(*summary_query(query, state.history_floor, state.day, state.legacy_watermark))

    def _write(self, route, subject, caller, path, key, body):
        cache_key = caller, key
        fingerprint = canonical(body)
        prior = self.completed.get(cache_key)
        if prior is not None:
            if prior.path != path or prior.body != fingerprint:
                conflict("idempotency_key_reuse")
            return prior.status, prior.payload
        status, payload, apply = prepare_write(self.state, route, subject, body)
        self.journal.append([caller, key, path, body, status, payload])
        if apply is not None:
            self.state.accept(body["day"], apply)
        self.completed[cache_key] = Completed(path, fingerprint, status, payload)
        return status, payload

    def _import(self, raw):
        initial, events, format_name, legacy_events, restrict_history, previous = unpack(read_json(raw))
        try:
            state, completed = self._restore(
                initial, events, verify=True, legacy_events=legacy_events,
                restrict_history=restrict_history, pre_stage_four_events=previous, legacy_only=format_name == LEGACY_FORMAT,
            )
        except RequestError as error:
            raise RequestError(422, "validation_failed") from error
        with self.lock:
            self.journal.replace(initial, events, legacy_events, restrict_history, previous)
            self.state, self.completed = state, completed
        return 204, None
