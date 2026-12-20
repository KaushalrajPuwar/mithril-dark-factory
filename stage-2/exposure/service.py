"""Request sequencing, durable retries, and state restoration."""

import json
from dataclasses import dataclass
from threading import RLock

from .contract import (
    ID, PACKAGE, VERSION, RequestError, canonical, conflict, exposure_query, fields, matches,
    read_json, require, resolve, valid_key, validate_reset, validate_write, version_number,
)
from .domain import State
from .journal import Journal, unpack
from .planner import plan_upgrades


@dataclass(frozen=True, slots=True)
class Completed:
    path: str
    body: str
    status: int
    payload: dict


def validate_saved_upgrades(state, day, slots, upgrades):
    require(type(upgrades) is list and len(upgrades) <= slots)
    selected = set()
    for upgrade in upgrades:
        fields(upgrade, ("deployment_id", "package", "version"))
        deployment_id, package, version = upgrade["deployment_id"], upgrade["package"], upgrade["version"]
        require(matches(deployment_id, ID) and matches(package, PACKAGE) and matches(version, VERSION))
        pair = deployment_id, package
        deployment = state.deployments.get(deployment_id)
        require(pair not in selected and deployment is not None and day % 7 in deployment.windows)
        current = deployment.packages.get(package)
        target = version_number(version)
        require(current is not None and target > current and target in state.release_versions[package])
        selected.add(pair)
    if len(upgrades) < slots:
        # A different planner may reopen an exposure while closing another, or assign a slot
        # to a non-closing upgrade. The contract requires that no unselected feasible pair remains.
        for deployment_id, deployment in state.deployments.items():
            if day % 7 not in deployment.windows:
                continue
            for advisory_id in deployment.exposures:
                advisory = state.advisories[advisory_id]
                package = advisory.package
                if (deployment_id, package) in selected:
                    continue
                current = deployment.packages[package]
                require(not any(target > current and not advisory.affects(target) for target in state.releases[package]))


def saved_plan(payload, verify):
    def choose(state, day, slots):
        if verify:
            fields(payload, ("plan",))
            fields(payload["plan"], ("day", "slots", "upgrades"))
        upgrades = payload["plan"]["upgrades"]
        if verify:
            validate_saved_upgrades(state, day, slots, upgrades)
        return upgrades

    return choose


def path_subject(state, route, identifier, team=None):
    if route.identifier == "deployment":
        return state.deployment(identifier, team)
    if route.identifier == "advisory":
        return state.advisory(identifier)
    return None


MUTATIONS = {
    "release": State.release,
    "advisory": State.publish,
    "exploited": State.exploit,
    "scan": State.scan,
    "change": State.change,
    "rotate": State.rotate,
}


def prepare_write(state, route, subject, body, choose=plan_upgrades):
    try:
        if body["day"] < state.day:
            conflict("stale_time")
        if route.operation == "plan":
            return state.plan(body, choose)
        return MUTATIONS[route.operation](state, subject, body)
    except RequestError as error:
        if error.status == 422:
            raise
        return error.status, error.response(), None


class Service:
    def __init__(self, database):
        self.lock = RLock()
        self.journal = Journal(database)
        self.state, self.completed = self._restore(
            self.journal.initial(), (json.loads(entry) for (entry,) in self.journal.entries()), verify=False
        )

    @staticmethod
    def _restore(initial, events, *, verify):
        if verify and initial is not None:
            validate_reset(initial)
        state = State(initial)
        completed = {}
        for entry in events:
            if verify:
                require(type(entry) is list and len(entry) == 6)
            role, key, path, body, original_status, original_payload = entry
            cache_key = role, key
            if verify:
                require(role in ("feed", "ops", "scanner") and (role, None) in state.callers)
                valid_key(key)
                require(type(path) is str and cache_key not in completed)
            route, identifier = resolve("POST", path)
            if verify:
                require(role in route.roles and route.validate is not None)
                validate_write(route, body)
            subject = path_subject(state, route, identifier)
            status, payload, apply = prepare_write(
                state, route, subject, body, saved_plan(original_payload, verify)
            )
            if verify:
                require(type(original_status) is int and status == original_status)
                require(canonical(payload) == canonical(original_payload))
            if apply is not None:
                state.accept(body["day"], apply)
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
            subject = path_subject(self.state, route, identifier, team)
            if route.validate is None:
                return 200, self._read(route, subject, query, team)
            body = read_json(raw)
            validate_write(route, body)
            valid_key(key)
            return self._write(route, subject, role, path, key, body)

    def _read(self, route, subject, query, team):
        if route.operation == "get_deployment":
            return {"deployment": subject.record()}
        if route.operation == "get_advisory":
            return {"advisory": subject.record()}
        if route.operation == "summary":
            return self.state.summary()
        arguments = exposure_query(query, lambda identifier: self.state.deployment(identifier, team))
        return self.state.exposures(team, *arguments)

    def _write(self, route, subject, role, path, key, body):
        cache_key = role, key
        fingerprint = canonical(body)
        prior = self.completed.get(cache_key)
        if prior is not None:
            if prior.path != path or prior.body != fingerprint:
                conflict("idempotency_key_reuse")
            return prior.status, prior.payload
        status, payload, apply = prepare_write(self.state, route, subject, body)
        self.journal.append([role, key, path, body, status, payload])
        if apply is not None:
            self.state.accept(body["day"], apply)
        self.completed[cache_key] = Completed(path, fingerprint, status, payload)
        return status, payload

    def _import(self, raw):
        initial, events = unpack(read_json(raw))
        try:
            state, completed = self._restore(initial, events, verify=True)
        except RequestError as error:
            raise RequestError(422, "validation_failed") from error
        with self.lock:
            self.journal.replace(initial, events)
            self.state, self.completed = state, completed
        return 204, None
