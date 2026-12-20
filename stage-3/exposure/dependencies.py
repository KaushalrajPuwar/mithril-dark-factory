"""Dependency provenance, plan constraints, and complete bundle search."""

from bisect import bisect_right
from dataclasses import dataclass

from .versions import parse_version


@dataclass(frozen=True, slots=True)
class Requirement:
    package: tuple[str, str]
    introduced: tuple | None
    fixed: tuple | None

    @classmethod
    def from_wire(cls, ecosystem, item):
        bounds = item["range"]
        low, high = bounds["introduced"], bounds["fixed"]
        return cls(
            (ecosystem, item["package"]),
            None if low is None else parse_version(ecosystem, low),
            None if high is None else parse_version(ecosystem, high),
        )

    def accepts(self, version):
        return version is not None and (
            (self.introduced is None or self.introduced <= version)
            and (self.fixed is None or version < self.fixed)
        )


def provenance(packages, declarations):
    edges = {}
    roots = set(packages)
    for package, installed in packages.items():
        targets = tuple(
            item.package for item in declarations.get(package, {}).get(installed.identity, ())
            if item.package in packages
        )
        edges[package] = targets
        roots.difference_update(targets)
    via = {package: [] for package in packages}
    for root in sorted(roots):
        seen = set()
        pending = [root]
        while pending:
            package = pending.pop()
            if package in seen:
                continue
            seen.add(package)
            via[package].append(root[1])
            pending.extend(edges[package])
    return {package: tuple(names) for package, names in via.items()}


def slot_key(deployment_id, package, target):
    return package, deployment_id if package[0] == "plain" else target


class DeploymentOptions:
    """Released targets and dependency constraints for one installed inventory."""

    def __init__(self, state, deployment):
        self.deployment_id = deployment.deployment_id
        self.current = {package: version.identity for package, version in deployment.packages.items()}
        self.declarations = {
            package: state.requirements[package] for package in self.current if package in state.requirements
        }
        self.releases = state.releases
        self.yanked = state.yanked
        self.newer = {}

    def targets(self, package):
        if package not in self.newer:
            versions = self.releases[package]
            newer = versions[bisect_right(versions, self.current[package]):]
            yanked = self.yanked.get(package, ())
            self.newer[package] = tuple(version for version in newer if version not in yanked)
        return self.newer[package]

    def first_violation(self, changes):
        for source, declarations in self.declarations.items():
            source_version = changes.get(source, self.current[source])
            for item in declarations.get(source_version, ()):
                if source in changes or item.package in changes:
                    target_version = changes.get(item.package, self.current.get(item.package))
                    if not item.accepts(target_version):
                        return source, item
        return None

    def repairs(self, changes, violation):
        source, item = violation
        target = item.package
        # At least one endpoint is upgraded and therefore fixed in this branch.
        if source in changes:
            if target not in changes and target in self.current:
                yield from ((target, version) for version in self.targets(target) if item.accepts(version))
        elif target in changes:
            for version in self.targets(source):
                requirements = self.declarations[source].get(version, ())
                if all(rule.package != target or rule.accepts(changes[target]) for rule in requirements):
                    yield source, version

    def closing_targets(self, advisory):
        return (version for version in self.targets(advisory.package) if not advisory.affects(version))

    def single(self, advisory, selected, paid, remaining):
        package = advisory.package
        for version in self.closing_targets(advisory):
            if remaining or slot_key(self.deployment_id, package, version) in paid:
                if self.first_violation(selected | {package: version}) is None:
                    return version
        return None

    def closing_bundle(self, advisory, selected, paid, remaining, *, minimum=False):
        """Search only upgrades that can repair a constraint on a tentative bundle."""
        package = advisory.package
        changes = dict(selected)
        best = None
        initial_size = len(changes)
        visited = set()

        def visit(name, version, budget):
            nonlocal best
            cost = slot_key(self.deployment_id, name, version) not in paid
            if cost > budget or (best is not None and len(changes) - initial_size + 1 >= len(best)):
                return False
            changes[name] = version
            identity = frozenset(changes.items())
            if identity not in visited:
                visited.add(identity)
                violation = self.first_violation(changes)
                if violation is None:
                    best = {key: value for key, value in changes.items() if key not in selected}
                    del changes[name]
                    return not minimum or len(best) == 1
                for next_name, target in self.repairs(changes, violation):
                    if visit(next_name, target, budget - cost):
                        del changes[name]
                        return True
            del changes[name]
            return False

        for version in self.closing_targets(advisory):
            if visit(package, version, remaining):
                break
        return best


def has_closing_extension(state, day, selected, paid, remaining):
    for deployment in state.deployments.values():
        if not deployment.exposures or not deployment.eligible(day):
            continue
        options = DeploymentOptions(state, deployment)
        choices = selected.get(deployment.deployment_id, {})
        for advisory_id in deployment.exposures:
            advisory = state.advisories[advisory_id]
            if advisory.package not in choices and options.closing_bundle(advisory, choices, paid, remaining):
                return True
    return False
