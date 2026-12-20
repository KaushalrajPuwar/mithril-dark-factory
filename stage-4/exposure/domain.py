"""In-memory fleet model and mutation prerequisites."""

from bisect import bisect_left, insort
from collections import defaultdict
from dataclasses import dataclass, field, replace

from .contract import conflict, missing
from .dependencies import Requirement, provenance
from .history import FleetHistory
from .versions import package_key, parse_version


@dataclass(frozen=True, slots=True)
class InstalledVersion:
    identity: tuple
    text: str


@dataclass(slots=True)
class Deployment:
    deployment_id: str
    team_id: str
    criticality: int
    windows: tuple
    packages: dict = field(default_factory=dict)
    exposures: dict = field(default_factory=dict)
    last_scan_day: int | None = None
    freezes: tuple = ()
    via: dict = field(default_factory=dict)

    def eligible(self, day):
        return day % 7 in self.windows and not any(start <= day <= end for start, end in self.freezes)

    def record(self):
        return {
            "deployment_id": self.deployment_id,
            "team_id": self.team_id,
            "criticality": self.criticality,
            "windows": list(self.windows),
            "packages": [
                {"ecosystem": ecosystem, "package": package, "version": version.text}
                for (ecosystem, package), version in sorted(self.packages.items())
            ],
            "last_scan_day": self.last_scan_day,
        }


@dataclass(slots=True)
class Advisory:
    advisory_id: str
    package: tuple[str, str]
    ranges: tuple
    wire_bounds: tuple
    severity: int
    likelihood: int
    published_day: int
    exploited_day: int | None = None

    @classmethod
    def from_body(cls, body):
        package = package_key(body)
        wire_bounds = tuple((entry["introduced"], entry["fixed"]) for entry in body["ranges"])
        bounds = tuple(
            tuple(parse_version(package[0], text) if text is not None else None for text in interval)
            for interval in wire_bounds
        )
        return cls(
            body["advisory_id"], package, bounds, wire_bounds, body["severity"], body["likelihood"], body["day"],
        )

    def affects(self, version):
        return any(
            (start is None or version >= start) and (stop is None or version < stop)
            for start, stop in self.ranges
        )

    def record(self):
        ecosystem, package = self.package
        return {
            "advisory_id": self.advisory_id,
            "ecosystem": ecosystem,
            "package": package,
            "ranges": [{"introduced": start, "fixed": stop} for start, stop in self.wire_bounds],
            "severity": self.severity,
            "likelihood": self.likelihood,
            "published_day": self.published_day,
            "exploited_day": self.exploited_day,
        }


@dataclass(frozen=True, slots=True)
class Exposure:
    opened_day: int
    fix_by: int

    @classmethod
    def open(cls, day, severity):
        for cutoff, duration in ((90, 7), (70, 30), (40, 90), (0, 180)):
            if severity >= cutoff:
                return cls(day, day + duration)


def weight(deployment, advisory, exposure, day):
    exploited = advisory.exploited_day is not None and advisory.exploited_day <= day
    return deployment.criticality * advisory.severity * (10 if exploited else 1) * (5 if day > exposure.fix_by else 1)


class State:
    def __init__(self, initial=None):
        self.day = 0
        self.history_floor = 0
        self.history = FleetHistory()
        self.deployments = {}
        self.advisories = {}
        self.advisories_by_package = defaultdict(dict)
        self.installed_by_package = defaultdict(set)
        self.releases = {}
        self.release_text = defaultdict(dict)
        self.requirements = {}
        self.yanked = defaultdict(set)
        self.plans = {}
        self.tokens = {}
        self.callers = {}
        self.used_tokens = set()
        self.cached_summary = None
        if initial is not None:
            for role in ("feed", "scanner", "ops"):
                self._set_token((role, None), initial[f"{role}_token"])
            for team in initial["teams"]:
                self._set_token(("team", team["team_id"]), team["token"])
            self.deployments = {
                item["deployment_id"]: Deployment(
                    item["deployment_id"], item["team_id"], item["criticality"], tuple(item["windows"])
                )
                for item in initial["deployments"]
            }
        self.deployment_ids = sorted(self.deployments)
        for deployment in self.deployments.values():
            self.history.record_deployment(0, deployment)

    def _set_token(self, caller, value):
        if caller in self.callers:
            del self.tokens[self.callers[caller]]
        self.tokens[value] = caller
        self.callers[caller] = value
        self.used_tokens.add(value)

    def deployment(self, identifier, team=None):
        item = self.deployments.get(identifier)
        if item is None or (team is not None and item.team_id != team):
            missing()
        return item

    def advisory(self, identifier):
        item = self.advisories.get(identifier)
        if item is None:
            missing()
        return item

    def release(self, _identifier, body):
        package = package_key(body)
        text = body["version"]
        version = parse_version(package[0], text)
        if version in self.release_text.get(package, ()):
            conflict("already_released")
        wire_requirements = body.get("requires", [])
        requirements = tuple(Requirement.from_wire(package[0], item) for item in wire_requirements)

        def apply():
            self.release_text[package][version] = text
            insort(self.releases.setdefault(package, []), version)
            if requirements:
                self.requirements.setdefault(package, {})[version] = requirements

        return 201, {"release": dict(body, ecosystem=package[0], requires=wire_requirements)}, apply

    def yank(self, _identifier, body):
        package = package_key(body)
        version = parse_version(package[0], body["version"])
        text = self.release_text.get(package, {}).get(version)
        if text is None:
            conflict("unknown_release")
        if version in self.yanked.get(package, ()):
            conflict("already_yanked")

        def apply():
            self.yanked[package].add(version)

        return 200, {"yank": dict(body, ecosystem=package[0], version=text)}, apply

    def publish(self, _identifier, body):
        item = Advisory.from_body(body)
        identifier = item.advisory_id
        if identifier in self.advisories:
            conflict("already_exists")

        def apply():
            self.advisories[identifier] = item
            self.advisories_by_package[item.package][identifier] = item
            for deployment_id in self.installed_by_package.get(item.package, ()):
                deployment = self.deployments[deployment_id]
                if item.affects(deployment.packages[item.package].identity):
                    self._set_exposure(deployment, identifier, item.published_day,
                                       Exposure.open(item.published_day, item.severity))

        return 201, {"advisory": item.record()}, apply

    def exploit(self, item, body):
        if item.exploited_day is not None:
            conflict("already_exploited")
        updated = replace(item, exploited_day=body["day"])

        def apply():
            self.advisories[item.advisory_id] = updated
            self.advisories_by_package[item.package][item.advisory_id] = updated

        return 200, {"advisory": updated.record()}, apply

    def scan(self, deployment, body):
        packages = {}
        for item in body["packages"]:
            package = package_key(item)
            text = item["version"]
            version = parse_version(package[0], text)
            if version not in self.release_text.get(package, ()):
                conflict("unknown_release")
            packages[package] = InstalledVersion(version, text)
        day = body["day"]
        updated = replace(
            deployment, packages=packages, last_scan_day=day, via=provenance(packages, self.requirements),
        )

        def apply():
            self.deployments[deployment.deployment_id] = updated
            self.history.record_deployment(day, updated)
            for name in deployment.packages.keys() - packages.keys():
                self.installed_by_package[name].remove(deployment.deployment_id)
                for identifier in self.advisories_by_package.get(name, ()):
                    self._set_exposure(updated, identifier, day, None)
            for name, version in packages.items():
                previous = deployment.packages.get(name)
                if previous is not None and version.identity == previous.identity:
                    continue
                if previous is None:
                    self.installed_by_package[name].add(deployment.deployment_id)
                for identifier, item in self.advisories_by_package.get(name, {}).items():
                    if not item.affects(version.identity):
                        self._set_exposure(updated, identifier, day, None)
                    elif identifier not in updated.exposures:
                        self._set_exposure(updated, identifier, day, Exposure.open(day, item.severity))

        return 200, {"deployment": updated.record()}, apply

    def freeze(self, team, body):
        deployment = self.deployment(body["deployment_id"], team)
        intervals = []
        for start, end in sorted((*deployment.freezes, (body["from"], body["until"]))):
            if intervals and start <= intervals[-1][1] + 1:
                intervals[-1] = intervals[-1][0], max(intervals[-1][1], end)
            else:
                intervals.append((start, end))
        updated = replace(deployment, freezes=tuple(intervals))

        def apply():
            self.deployments[deployment.deployment_id] = updated

        return 201, {"freeze": body}, apply

    def change(self, deployment, body):
        updated = replace(
            deployment,
            criticality=body.get("criticality", deployment.criticality),
            windows=tuple(body.get("windows", deployment.windows)),
        )

        def apply():
            self.deployments[deployment.deployment_id] = updated
            self.history.record_deployment(body["day"], updated)

        return 200, {"deployment": updated.record()}, apply

    def rotate(self, _identifier, body):
        selector = "team_id" if "team_id" in body else "role"
        value = body[selector]
        caller = ("team", value) if selector == "team_id" else (value, None)
        if caller not in self.callers:
            missing()
        if body["token"] in self.used_tokens:
            conflict("token_taken")

        def apply():
            self._set_token(caller, body["token"])

        return 200, {"token": {selector: value, "day": body["day"]}}, apply

    def plan(self, body, choose):
        day, slots = body["day"], body["slots"]
        if day in self.plans:
            conflict("already_planned")
        plan = {"day": day, "slots": slots, "upgrades": choose(self, day, slots)}

        def apply():
            self.plans[day] = plan

        return 201, {"plan": plan}, apply

    def accept(self, day, apply):
        apply()
        self.day = day
        self.cached_summary = None

    def _set_exposure(self, deployment, identifier, day, exposure):
        if exposure is None:
            if deployment.exposures.pop(identifier, None) is None:
                return
        else:
            deployment.exposures[identifier] = exposure
        self.history.record_exposure(day, deployment.deployment_id, identifier, exposure)

    def deployment_at(self, deployment, day):
        if day == self.day:
            return deployment
        return self.history.deployments[deployment.deployment_id].at(day)

    def _open_at(self, deployment, day):
        if day == self.day:
            return deployment.exposures.items()
        return self.history.exposures_at(deployment.deployment_id, day)

    def exposures(self, team, deployment_id, limit, after, ecosystem, day=None):
        if day is None:
            day = self.day
        result = []
        if deployment_id is None:
            start = bisect_left(self.deployment_ids, after[0])
            identifiers = self.deployment_ids[start:]
        else:
            identifiers = (deployment_id,) if deployment_id >= after[0] else ()
        for identifier in identifiers:
            deployment = self.deployments[identifier]
            if team is not None and deployment.team_id != team:
                continue
            deployment = self.deployment_at(deployment, day)
            for advisory_id, exposure in sorted(self._open_at(deployment, day)):
                if (identifier, advisory_id) <= after:
                    continue
                advisory = self.advisories[advisory_id]
                if ecosystem is not None and advisory.package[0] != ecosystem:
                    continue
                if len(result) == limit:
                    return {"exposures": result, "has_more": True}
                result.append({
                    "deployment_id": identifier,
                    "advisory_id": advisory_id,
                    "ecosystem": advisory.package[0],
                    "package": advisory.package[1],
                    "version": deployment.packages[advisory.package].text,
                    "opened_day": exposure.opened_day,
                    "fix_by": exposure.fix_by,
                    "exploited": advisory.exploited_day is not None and advisory.exploited_day <= day,
                    "overdue": day > exposure.fix_by,
                    "via": list(deployment.via[advisory.package]),
                })
        return {"exposures": result, "has_more": False}

    def summary(self, day=None):
        if day is None:
            day = self.day
        if day == self.day and self.cached_summary is not None:
            return self.cached_summary
        open_count = overdue = exploited = risk = 0
        for deployment in self.deployments.values():
            deployment = self.deployment_at(deployment, day)
            for identifier, exposure in self._open_at(deployment, day):
                advisory = self.advisories[identifier]
                open_count += 1
                overdue += day > exposure.fix_by
                exploited += advisory.exploited_day is not None and advisory.exploited_day <= day
                risk += weight(deployment, advisory, exposure, day)
        result = {
            "day": day,
            "open_exposures": open_count,
            "overdue": overdue,
            "exploited_open": exploited,
            "risk": risk,
        }
        if day == self.day:
            self.cached_summary = result
        return result
