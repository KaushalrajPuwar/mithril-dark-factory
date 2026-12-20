"""In-memory fleet model and mutation prerequisites."""

from bisect import bisect_left, bisect_right, insort
from collections import defaultdict
from dataclasses import dataclass, field, replace

from .contract import conflict, missing
from .dependencies import Requirement, provenance
from .history import FleetHistory, InstalledTimeline, Scan, Timeline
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


@dataclass(frozen=True, slots=True)
class Advisory:
    advisory_id: str
    package: tuple[str, str]
    ranges: tuple
    wire_bounds: tuple
    severity: int
    likelihood: int
    published_day: int
    exploited_day: int | None = None
    amended_day: int | None = None
    withdrawn_day: int | None = None

    @staticmethod
    def parse_ranges(ecosystem, ranges):
        wire_bounds = tuple((entry["introduced"], entry["fixed"]) for entry in ranges)
        bounds = tuple(
            tuple(parse_version(ecosystem, text) if text is not None else None for text in interval)
            for interval in wire_bounds
        )
        return bounds, wire_bounds

    @classmethod
    def from_body(cls, body):
        package = package_key(body)
        bounds, wire_bounds = cls.parse_ranges(package[0], body["ranges"])
        return cls(
            body["advisory_id"], package, bounds, wire_bounds, body["severity"], body["likelihood"], body["day"],
        )

    def affects(self, version):
        return self.withdrawn_day is None and any(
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
            "amended_day": self.amended_day,
            "withdrawn_day": self.withdrawn_day,
        }


@dataclass(frozen=True, slots=True)
class Exposure:
    opened_day: int
    fix_by: int

    @classmethod
    def open(cls, day, severity):
        duration = (180, 90, 30, 7)[bisect_right((40, 70, 90), severity)]
        return cls(day, day + duration)


def weight(deployment, advisory, exposure, day):
    exploited = advisory.exploited_day is not None and advisory.exploited_day <= day
    return deployment.criticality * advisory.severity * (10 if exploited else 1) * (5 if day > exposure.fix_by else 1)


class State:
    def __init__(self, initial=None):
        self.day = 0
        self.history_floor = 0
        self.legacy_watermark = 0
        self.sequence = 0
        self.history = FleetHistory()
        self.deployments = {}
        self.advisories = {}
        self.advisories_by_package = defaultdict(dict)
        self.installed_by_package = defaultdict(set)
        self.exploit_sequences = {}
        self.acceptances = {}
        self.releases = {}
        self.release_text = defaultdict(dict)
        self.requirements = {}
        self.yanked = defaultdict(set)
        self.plans = {}
        self.plan_sequences = {}
        self.tokens = {}
        self.callers = {}
        self.used_tokens = set()
        self.cached_summaries = {}
        self.cached_historical_exposures = {}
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
            self.history.settings[deployment.deployment_id].record(0, 0, (deployment.criticality, deployment.windows))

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
            self._record_revision(item, body["day"])

        return 201, {"advisory": item.record()}, apply

    def _record_revision(self, item, day):
        identifier, package = item.advisory_id, item.package
        self.advisories[identifier] = item
        self.advisories_by_package[package][identifier] = item
        self.history.advisories[identifier].record(day, self.sequence, item)
        for deployment_id in self.installed_by_package.get(package, ()):
            deployment = self.deployments[deployment_id]
            exposures = deployment.exposures
            if item.affects(deployment.packages[package].identity):
                previous = exposures.get(identifier)
                opened_day = previous.opened_day if previous is not None else day
                exposures[identifier] = Exposure.open(opened_day, item.severity)
            else:
                exposures.pop(identifier, None)

    def amend(self, item, body):
        self._require_active(item)
        bounds, wire_bounds = item.ranges, item.wire_bounds
        if "ranges" in body:
            bounds, wire_bounds = item.parse_ranges(item.package[0], body["ranges"])
        day = body["day"]
        updated = replace(item, ranges=bounds, wire_bounds=wire_bounds,
                          severity=body.get("severity", item.severity), amended_day=day)
        return 200, {"advisory": updated.record()}, lambda: self._record_revision(updated, day)

    def withdraw(self, item, body):
        self._require_active(item)
        day = body["day"]
        updated = replace(item, withdrawn_day=day)
        return 200, {"advisory": updated.record()}, lambda: self._record_revision(updated, day)

    @staticmethod
    def _require_active(item):
        if item.withdrawn_day is not None:
            conflict("withdrawn")

    def exploit(self, item, body):
        self._require_active(item)
        if item.exploited_day is not None:
            conflict("already_exploited")
        effective = body.get("since", body["day"])
        if effective < item.published_day:
            conflict("before_publication")
        updated = replace(item, exploited_day=effective)

        def apply():
            self.advisories[item.advisory_id] = updated
            self.advisories_by_package[item.package][item.advisory_id] = updated
            self.exploit_sequences[item.advisory_id] = self.sequence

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
        identifier = deployment.deployment_id
        latest = deployment.last_scan_day is None or day >= deployment.last_scan_day
        scan = Scan(day, packages, provenance(packages, self.requirements))
        updated = replace(deployment, packages=packages, last_scan_day=day, via=scan.via) if latest else deployment

        def apply():
            self.history.scans[identifier].record(day, self.sequence, scan)
            if day < self.day:
                # An inserted scan can split or extend a current exposure even
                # when a later scan still determines the installed packages.
                updated.exposures = {
                    advisory.advisory_id: exposure
                    for advisory, exposure in self._historical_open(updated, self.day, self.sequence)
                }
            else:
                self._advance_scan(deployment, updated, day)
            if latest:
                for name in deployment.packages.keys() - packages.keys():
                    self.installed_by_package[name].remove(identifier)
                for name in packages.keys() - deployment.packages.keys():
                    self.installed_by_package[name].add(identifier)
                self.deployments[identifier] = updated

        return 200, {"deployment": updated.record()}, apply

    def _advance_scan(self, deployment, updated, day):
        packages = updated.packages
        exposures = updated.exposures
        for name in deployment.packages.keys() - packages.keys():
            for identifier in self.advisories_by_package.get(name, ()):
                exposures.pop(identifier, None)
        for name, version in packages.items():
            previous = deployment.packages.get(name)
            if previous is not None and version.identity == previous.identity:
                continue
            for identifier, item in self.advisories_by_package.get(name, {}).items():
                if not item.affects(version.identity):
                    exposures.pop(identifier, None)
                elif identifier not in exposures:
                    exposures[identifier] = Exposure.open(day, item.severity)

    def accept_risk(self, team, body):
        identifier, advisory_id = body["deployment_id"], body["advisory_id"]
        deployment = self.deployment(identifier, team)
        if advisory_id not in deployment.exposures:
            conflict("not_exposed")
        day, until = body["day"], body["until"]
        pair = identifier, advisory_id

        def apply():
            timeline = self.acceptances.setdefault(pair, Timeline())
            previous = timeline.values[-1] if timeline.values else 0
            timeline.record(day, self.sequence, max(previous, until))

        return 201, {"acceptance": {"deployment_id": identifier, "advisory_id": advisory_id,
                                     "from": day, "until": until}}, apply

    def accepted_until(self, deployment_id, advisory_id, day, cutoff=None):
        timeline = self.acceptances.get((deployment_id, advisory_id))
        if timeline is None:
            return None
        if cutoff is None and day >= self.day:
            until = timeline.values[-1]
        else:
            until = timeline.at(day, self.sequence if cutoff is None else cutoff)
        return until if until is not None and until >= day else None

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
            self.history.settings[deployment.deployment_id].record(
                body["day"], self.sequence, (updated.criticality, updated.windows),
            )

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
            self.plan_sequences[day] = self.sequence

        return 201, {"plan": plan}, apply

    def accept(self, day, apply):
        self.sequence += 1
        apply()
        if day > self.day:
            self.day = day
            self.history.advance(day, self.sequence)

    def deployment_at(self, deployment, day, cutoff=None):
        if cutoff is None:
            cutoff = self.sequence
        if day == self.day and cutoff == self.sequence:
            return deployment
        identifier = deployment.deployment_id
        criticality, windows = self.history.settings[identifier].at(day, cutoff)
        timeline = self.history.scans.get(identifier)
        scan = timeline.at(day, cutoff) if timeline is not None else None
        return replace(deployment, criticality=criticality, windows=windows,
                       packages=scan.packages if scan is not None else {},
                       via=scan.via if scan is not None else {},
                       last_scan_day=scan.day if scan is not None else None)

    def _historical_open(self, deployment, day, cutoff, ecosystem=None):
        if not deployment.packages:
            return
        scans = self.history.scans[deployment.deployment_id]
        scan_index = scans.index_at(day, cutoff)
        for package, installed in deployment.packages.items():
            if ecosystem is not None and package[0] != ecosystem:
                continue
            versions = None
            for identifier in self.advisories_by_package.get(package, ()):
                revisions = self.history.advisories[identifier]
                index = revisions.index_at(day, cutoff)
                if index < 0:
                    continue
                advisory = revisions.values[index]
                if advisory.withdrawn_day is not None or not advisory.affects(installed.identity):
                    continue
                if versions is None:
                    versions = InstalledTimeline(scans, scan_index, package, cutoff)
                opened_day = self.history.opening(versions, revisions, index, cutoff)
                if opened_day is not None:
                    yield advisory, Exposure.open(opened_day, advisory.severity)

    def _open_at(self, deployment, day, cutoff, ecosystem=None):
        if day == self.day and cutoff == self.sequence:
            for identifier, exposure in deployment.exposures.items():
                advisory = self.advisories[identifier]
                if ecosystem is None or advisory.package[0] == ecosystem:
                    yield advisory, exposure
            return
        if ecosystem is not None:
            yield from self._historical_open(deployment, day, cutoff, ecosystem)
            return

        # The accepted prefix is immutable. Reuse exposure reconstruction for
        # adjacent pages and a summary of that same historical view.
        view = day, cutoff
        by_deployment = self.cached_historical_exposures.get(view)
        if by_deployment is None:
            if len(self.cached_historical_exposures) == 2:
                del self.cached_historical_exposures[next(iter(self.cached_historical_exposures))]
            by_deployment = self.cached_historical_exposures[view] = {}
        identifier = deployment.deployment_id
        if identifier not in by_deployment:
            by_deployment[identifier] = tuple(self._historical_open(deployment, day, cutoff))
        yield from by_deployment[identifier]

    def _exploited(self, identifier, day, cutoff):
        effective = self.advisories[identifier].exploited_day
        return effective is not None and effective <= day and self.exploit_sequences[identifier] <= cutoff

    def exposures(self, team, deployment_id, limit, after, ecosystem, day=None, known=None):
        if day is None:
            day = self.day
        cutoff = self.sequence if known is None else self.history.cutoff(known, self.sequence)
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
            deployment = self.deployment_at(deployment, day, cutoff)
            for advisory, exposure in sorted(self._open_at(deployment, day, cutoff, ecosystem),
                                             key=lambda pair: pair[0].advisory_id):
                advisory_id = advisory.advisory_id
                if (identifier, advisory_id) <= after:
                    continue
                if len(result) == limit:
                    return {"exposures": result, "has_more": True}
                accepted_until = self.accepted_until(identifier, advisory_id, day, cutoff)
                result.append({
                    "deployment_id": identifier,
                    "advisory_id": advisory_id,
                    "ecosystem": advisory.package[0],
                    "package": advisory.package[1],
                    "version": deployment.packages[advisory.package].text,
                    "opened_day": exposure.opened_day,
                    "fix_by": exposure.fix_by,
                    "exploited": self._exploited(advisory_id, day, cutoff),
                    "overdue": accepted_until is None and day > exposure.fix_by,
                    "accepted_until": accepted_until,
                    "via": list(deployment.via[advisory.package]),
                })
        return {"exposures": result, "has_more": False}

    def summary(self, day=None, known=None):
        if day is None:
            day = self.day
        cutoff = self.sequence if known is None else self.history.cutoff(known, self.sequence)
        cache_key = day, cutoff
        if cache_key in self.cached_summaries:
            return self.cached_summaries[cache_key]
        open_count = overdue = exploited = risk = 0
        for deployment in self.deployments.values():
            deployment = self.deployment_at(deployment, day, cutoff)
            for advisory, exposure in self._open_at(deployment, day, cutoff):
                identifier = advisory.advisory_id
                is_exploited = self._exploited(identifier, day, cutoff)
                open_count += 1
                exploited += is_exploited
                if self.accepted_until(deployment.deployment_id, identifier, day, cutoff) is None:
                    is_overdue = day > exposure.fix_by
                    overdue += is_overdue
                    risk += deployment.criticality * advisory.severity * (10 if is_exploited else 1) * (5 if is_overdue else 1)
        result = {
            "day": day,
            "open_exposures": open_count,
            "overdue": overdue,
            "exploited_open": exploited,
            "risk": risk,
        }
        # An accepted prefix never changes, even when newer scans refer back to it.
        if len(self.cached_summaries) == 32:
            del self.cached_summaries[next(iter(self.cached_summaries))]
        self.cached_summaries[cache_key] = result
        return result
