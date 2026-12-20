"""Dependency provenance, plan constraints, and complete bundle search."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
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


class ReleaseClasses:
    """Versions with the same requirements and position relative to every incoming bound."""

    def __init__(self, declarations):
        self.declarations = declarations
        self.boundaries = None
        self.identities = {}

    def identity(self, package, version):
        key = package, version
        if key not in self.identities:
            if self.boundaries is None:
                boundaries = defaultdict(set)
                for releases in self.declarations.values():
                    for requirements in releases.values():
                        for item in requirements:
                            boundaries[item.package].update(bound for bound in (item.introduced, item.fixed)
                                                            if bound is not None)
                self.boundaries = {name: sorted(bounds) for name, bounds in boundaries.items()}
            self.identities[key] = (
                self.declarations.get(package, {}).get(version, ()),
                bisect_right(self.boundaries.get(package, ()), version),
            )
        return self.identities[key]


class DeploymentOptions:
    """Released targets and dependency constraints for one installed inventory."""

    def __init__(self, state, deployment, release_classes=None):
        self.deployment_id = deployment.deployment_id
        self.current = {package: version.identity for package, version in deployment.packages.items()}
        self.declarations = {
            package: state.requirements[package] for package in self.current if package in state.requirements
        }
        self.releases = state.releases
        self.yanked = state.yanked
        self.release_classes = release_classes if release_classes is not None else ReleaseClasses(state.requirements)
        self.newer = {}
        self.reachable = {}
        self.incoming = {}
        for source, declarations in self.declarations.items():
            for item in declarations.get(self.current[source], ()):
                self.incoming.setdefault(item.package, []).append((source, item))

    def targets(self, package):
        if package not in self.newer:
            versions = self.releases[package]
            newer = versions[bisect_right(versions, self.current[package]):]
            yanked = self.yanked.get(package, ())
            self.newer[package] = tuple(version for version in newer if version not in yanked)
        return self.newer[package]

    def independent(self, package):
        return package not in self.declarations and package not in self.incoming

    def first_violation(self, changes):
        return next(self.violations(changes), None)

    def violations(self, changes):
        if not self.declarations:
            return
        for source, version in changes.items():
            for item in self.declarations.get(source, {}).get(version, ()):
                if not item.accepts(changes.get(item.package, self.current.get(item.package))):
                    yield source, item
            for owner, item in self.incoming.get(source, ()):
                if owner not in changes and not item.accepts(version):
                    yield owner, item

    def eligible_targets(self, package, versions, paid, budget):
        seen = set()
        for version in versions:
            cost = slot_key(self.deployment_id, package, version) not in paid
            if cost <= budget and self.preconditions_reachable(package, version):
                equivalence = self.release_classes.identity(package, version), cost
                if equivalence not in seen:
                    seen.add(equivalence)
                    yield version, cost

    def preconditions_reachable(self, package, version):
        key = package, version
        if key not in self.reachable:
            self.reachable[key] = all(self.can_satisfy(item)
                                      for item in self.declarations.get(package, {}).get(version, ())) and all(
                item.accepts(version) or self.targets(owner) for owner, item in self.incoming.get(package, ())
            )
        return self.reachable[key]

    def can_satisfy(self, item):
        current = self.current.get(item.package)
        if current is None:
            return False
        if item.accepts(current):
            return True
        available = self.targets(item.package)
        first = bisect_left(available, item.introduced) if item.introduced is not None else 0
        return first != len(available) and item.accepts(available[first])

    def repair_options(self, changes, violations, paid, budget, newest):
        incoming = defaultdict(list)
        outgoing = defaultdict(set)
        for source, item in violations:
            target = item.package
            if source in changes:
                if target in changes or target not in self.current:
                    return None, ()
                incoming[target].append(item)
            else:
                outgoing[source].add(target)

        # Every listed variable has to move. Branch on the smallest domain and
        # reject immediately when the forced repairs cannot share the slot budget.
        least = None
        options = ()
        forced_cost = 0
        for package in dict.fromkeys((*incoming, *outgoing)):
            versions = self.targets(package)
            compatible = []
            constraints = incoming.get(package, ())
            broken_targets = outgoing.get(package, ())
            declarations = self.declarations.get(package, {})
            ordered = reversed(versions) if newest else versions
            for version, cost in self.eligible_targets(package, ordered, paid, budget):
                if all(rule.accepts(version) for rule in constraints) and all(
                    rule.package not in broken_targets or rule.accepts(changes[rule.package])
                    for rule in declarations.get(version, ())
                ):
                    compatible.append((version, cost))
            if not compatible:
                return None, ()
            forced_cost += min(cost for _, cost in compatible)
            if forced_cost > budget:
                return None, ()
            if least is None or len(compatible) < len(options):
                least, options = package, compatible
        return least, options

    def closing_targets(self, advisory):
        return (version for version in self.targets(advisory.package) if not advisory.affects(version))

    def closing_bundle(self, advisory, selected, paid, remaining, *, minimum=False):
        """Search only upgrades that can repair a constraint on a tentative bundle."""
        return self.bundle_for_targets(advisory.package, self.closing_targets(advisory), selected,
                                       paid, remaining, minimum=minimum)

    def bundle_for_targets(self, package, targets, selected, paid, remaining, *, minimum=False,
                           newest=False, time_left=None):
        if not self.declarations or (self.independent(package) and not selected):
            version = next((version for version in targets
                            if remaining or slot_key(self.deployment_id, package, version) in paid), None)
            return {package: version} if version is not None else None
        changes = dict(selected)
        best = None
        initial_size = len(changes)

        def visit(name, version, budget, cost):
            nonlocal best
            if time_left is not None and not time_left():
                return True
            if best is not None and len(changes) - initial_size + 1 >= len(best):
                return False
            changes[name] = version
            budget -= cost
            violations = tuple(self.violations(changes))
            if not violations:
                best = {key: value for key, value in changes.items() if key not in selected}
                del changes[name]
                return not minimum or len(best) == 1
            next_name, options = self.repair_options(changes, violations, paid, budget, newest)
            for target, extra in options:
                if visit(next_name, target, budget, extra):
                    del changes[name]
                    return True
            del changes[name]
            return False

        for version, cost in self.eligible_targets(package, targets, paid, remaining):
            if visit(package, version, remaining, cost):
                break
        return best


def has_closing_extension(state, day, selected, paid, remaining):
    classes = ReleaseClasses(state.requirements)
    for deployment in state.deployments.values():
        if not deployment.exposures or not deployment.eligible(day):
            continue
        options = DeploymentOptions(state, deployment, classes)
        choices = selected.get(deployment.deployment_id, {})
        for advisory_id in deployment.exposures:
            advisory = state.advisories[advisory_id]
            if advisory.package not in choices and options.closing_bundle(advisory, choices, paid, remaining):
                return True
    return False
