"""Schedule feasible bundles by their effect on fleet risk and shared slot cost."""

from collections import defaultdict
from dataclasses import dataclass
from heapq import heappop, heappush
from math import exp
from time import monotonic

from .dependencies import DeploymentOptions, ReleaseClasses, slot_key
from .domain import Exposure, weight


class PackageRisk:
    def __init__(self, advisory_rows, releases, yanked):
        self.advisories = tuple(advisory_rows)
        self.affected = {}
        self.scores = {}
        newest = next((version for version in reversed(releases) if version not in yanked), None)
        self.safe_latest = newest if newest is not None and not self.mask(newest) else None

    def mask(self, version):
        if version not in self.affected:
            self.affected[version] = sum(1 << index for index, advisory in enumerate(self.advisories)
                                         if advisory.affects(version))
        return self.affected[version]


class Forecast:
    """Expected severity weighted by exploit risk and deadline over a short horizon."""

    def __init__(self, day):
        self.day = day
        self.costs = {}
        self.new_deadlines = {}

    def cost(self, advisory, fix_by, horizon):
        on_time = min(horizon, max(0, fix_by - self.day + 1))
        key = advisory.advisory_id, on_time, horizon
        if key not in self.costs:
            if advisory.exploited_day is not None:
                total = 10000 * (horizon + 4 * (horizon - on_time))
            else:
                age = min(1000, self.day - advisory.published_day)
                residual = advisory.likelihood * exp(-age / 10)
                probability = residual / (1000 - advisory.likelihood + residual)
                total = sum((1000 + round(9000 * probability * (1 - exp(-offset / 10)))) *
                            (1 if offset < on_time else 5) for offset in range(horizon))
            self.costs[key] = advisory.severity * total
        return self.costs[key]

    def hypothetical(self, advisory, horizon):
        if advisory.severity not in self.new_deadlines:
            self.new_deadlines[advisory.severity] = Exposure.open(self.day, advisory.severity).fix_by
        return self.cost(advisory, self.new_deadlines[advisory.severity], horizon)


def members(mask):
    while mask:
        bit = mask & -mask
        yield bit.bit_length() - 1
        mask ^= bit


class Site:
    def __init__(self, state, deployment, forecast, packages, classes):
        self.deployment = deployment
        self.options = DeploymentOptions(state, deployment, classes)
        self.forecast = forecast
        self.packages = packages
        self.selected = {}
        self.scores = {}
        self.closers = {}
        next_window = next((offset for offset in range(1, 22) if deployment.eligible(forecast.day + offset)), 22)
        self.horizon = 7 + next_window

    def impacts(self, package):
        if package not in self.scores:
            risk = self.packages.get(package)
            if risk is None:
                self.scores[package] = {}
                return self.scores[package]
            installed = self.options.current[package]
            current = risk.mask(installed)
            open_indices = tuple(members(current))
            deadlines = tuple(self.deployment.exposures[risk.advisories[index].advisory_id].fix_by
                              for index in open_indices)
            key = installed, deadlines, self.horizon
            if key not in risk.scores:
                active = {index: self.forecast.cost(risk.advisories[index], deadline, self.horizon)
                          for index, deadline in zip(open_indices, deadlines)}
                by_mask = {}
                impacts = {}
                for version in self.options.targets(package):
                    affected = risk.mask(version)
                    if affected not in by_mask:
                        closed = current & ~affected
                        benefit = sum(active[index] for index in members(closed))
                        introduced = sum(self.forecast.hypothetical(risk.advisories[index], self.horizon)
                                         for index in members(affected & ~current))
                        by_mask[affected] = bool(closed), benefit - introduced
                    impacts[version] = by_mask[affected]
                risk.scores[key] = impacts
            self.scores[package] = risk.scores[key]
        return self.scores[package]

    def benefit(self, bundle):
        return self.deployment.criticality * sum(impacts[version][1] for package, version in bundle.items()
                                                 if (impacts := self.impacts(package)))

    def clear_benefit(self, package):
        risk = self.packages[package]
        current = risk.mask(self.options.current[package])
        return self.deployment.criticality * sum(self.forecast.cost(
            risk.advisories[index], self.deployment.exposures[risk.advisories[index].advisory_id].fix_by,
            self.horizon,
        ) for index in members(current))

    def closing(self, package):
        if package not in self.closers:
            impacts = self.impacts(package)
            self.closers[package] = sorted((version for version, (closes, _) in impacts.items() if closes),
                                           key=lambda version: (impacts[version][1], version), reverse=True)
        return self.closers[package]

    def proposals(self, package):
        targets = self.closing(package)
        if not self.options.independent(package):
            return targets[:4]
        risk = self.packages[package]
        by_mask = {}
        for target in targets:
            affected = risk.mask(target)
            if affected not in by_mask:
                by_mask[affected] = target
                if len(by_mask) == 4 or (not affected and len(by_mask) == 1):
                    break
        return by_mask.values()

    def extension_targets(self, package):
        if package in self.closers:
            return self.closers[package]
        risk = self.packages[package]
        current = risk.mask(self.options.current[package])
        return (version for version in reversed(self.options.targets(package)) if current & ~risk.mask(version))


@dataclass(slots=True)
class Batch:
    slots: frozenset
    choices: list
    gain: int
    revision: int = 0


def make_upgrade(state, deployment_id, package, version):
    ecosystem, name = package
    return {"deployment_id": deployment_id, "ecosystem": ecosystem, "package": name,
            "version": state.release_text[package][version]}


def unconstrained_latest(state, day, slots):
    """When a common safe release dominates, each purchase covers a disjoint group."""
    targets = {}
    forecast = Forecast(day)
    gains = defaultdict(int)
    purchases = defaultdict(list)
    for deployment in state.deployments.values():
        if not deployment.exposures or not deployment.eligible(day):
            continue
        deployment_id = deployment.deployment_id
        next_window = next((offset for offset in range(1, 22) if deployment.eligible(day + offset)), 22)
        package_gains = defaultdict(int)
        for advisory_id, exposure in deployment.exposures.items():
            advisory = state.advisories[advisory_id]
            package = advisory.package
            if package not in targets:
                yanked = state.yanked.get(package, ())
                newest = next((version for version in reversed(state.releases[package]) if version not in yanked), None)
                if newest is not None and any(item.affects(newest) for item in state.advisories_by_package[package].values()):
                    return None
                targets[package] = newest
            newest = targets[package]
            if newest is not None and newest > deployment.packages[package].identity:
                package_gains[package] += 1 + forecast.cost(advisory, exposure.fix_by, 7 + next_window)
        for package, gain in package_gains.items():
            newest = targets[package]
            group = slot_key(deployment_id, package, newest)
            gains[group] += gain * deployment.criticality
            purchases[group].append((deployment_id, package, newest))

    chosen = sorted(purchases, key=gains.__getitem__, reverse=True)[:slots]
    return [make_upgrade(state, *upgrade) for group in chosen for upgrade in purchases[group]]


def buy_batches(batches, slots, paid, time_left):
    """Buy the best currently valid aggregate gain per additional slot."""
    queue = []
    by_slot = defaultdict(list)

    def push(index):
        batch = batches[index]
        cost = len(batch.slots - paid)
        batch.revision += 1
        if batch.gain > 0 and cost <= slots - len(paid):
            priority = batch.gain / cost if cost else float("inf")
            heappush(queue, (-priority, -batch.gain, index, batch.revision))

    for index, batch in enumerate(batches):
        for key in batch.slots:
            by_slot[key].append(index)
        push(index)

    while queue and time_left():
        _, _, index, revision = heappop(queue)
        batch = batches[index]
        if revision != batch.revision:
            continue
        valid = [(site, bundle, gain) for site, bundle, gain in batch.choices
                 if not site.selected or (site.selected.keys().isdisjoint(bundle)
                                          and (not site.options.declarations or
                                               site.options.first_violation(site.selected | bundle) is None))]
        if len(valid) != len(batch.choices):
            batch.choices = valid
            batch.gain = sum(gain for _, _, gain in valid)
            push(index)
            continue
        extra = batch.slots - paid
        if len(extra) > slots - len(paid):
            continue
        for site, bundle, _ in valid:
            site.selected.update(bundle)
        batch.revision += 1
        paid.update(extra)
        for affected in {other for key in extra for other in by_slot[key] if other != index}:
            push(affected)


def plan_upgrades(state, day, slots):
    if not slots:
        return []
    if not state.requirements:
        simple = unconstrained_latest(state, day, slots)
        if simple is not None:
            return simple

    started = monotonic()
    collect_until = started + .075
    cutoff = started + .120

    def time_left():
        return monotonic() < cutoff

    def collect_more():
        return monotonic() < collect_until

    package_risk = {package: PackageRisk(rows.values(), state.releases.get(package, ()), state.yanked.get(package, ()))
                    for package, rows in state.advisories_by_package.items()}
    release_classes = ReleaseClasses(state.requirements)
    forecast = Forecast(day)
    sites = []
    exposed_sites = defaultdict(list)
    package_weight = defaultdict(int)
    for deployment in state.deployments.values():
        if not deployment.exposures or not deployment.eligible(day):
            continue
        site = Site(state, deployment, forecast, package_risk, release_classes)
        sites.append(site)
        exposure_weight = defaultdict(int)
        for advisory_id, exposure in deployment.exposures.items():
            advisory = state.advisories[advisory_id]
            exposure_weight[advisory.package] += 1 + weight(deployment, advisory, exposure, day)
        for package, risk in exposure_weight.items():
            package_weight[package] += risk
            exposed_sites[package].append((site, risk))

    # Collect a whole package cohort before moving on to the next one so a time
    # cutoff does not repeatedly give an advantage to the same deployment IDs.
    opportunities = [(site, package) for package in sorted(exposed_sites, key=lambda p: (-package_weight[p], p))
                     for site, _ in sorted(exposed_sites[package], key=lambda entry: -entry[1])]

    groups = defaultdict(dict)
    paid = set()
    for site, package in opportunities:
        if not collect_more():
            break
        independent = site.options.independent(package)
        latest = package_risk[package].safe_latest
        can_clear = independent and latest is not None and latest > site.options.current[package]
        for version in (latest,) if can_clear else site.proposals(package):
            bundle = ({package: version} if independent else
                      site.options.bundle_for_targets(package, (version,), site.selected, paid, min(slots, 6),
                                                     newest=True, time_left=collect_more))
            if not bundle:
                continue
            gain = site.clear_benefit(package) if can_clear else site.benefit(bundle)
            if gain <= 0:
                continue
            keys = frozenset(slot_key(site.deployment.deployment_id, name, target)
                             for name, target in bundle.items())
            group = groups[keys]
            prior = group.get(site)
            if prior is None or gain > prior[2]:
                group[site] = (site, bundle, gain)
            if package[0] == "plain" and len(bundle) == 1:
                break

    batches = [Batch(keys, list(group.values()), sum(gain for _, _, gain in group.values()))
               for keys, group in groups.items()]
    buy_batches(batches, slots, paid, time_left)

    # An unsuccessful extension stays impossible. Combining a later feasible
    # extension with the intervening moves of that deployment would have fit
    # the earlier budget and met the same dependency constraints.
    for site, package in opportunities:
        remaining = slots - len(paid)
        if not remaining:
            break
        if package in site.selected:
            continue
        deployment_id = site.deployment.deployment_id
        bundle = site.options.bundle_for_targets(package, site.extension_targets(package), site.selected, paid,
                                                remaining, newest=True)
        if bundle:
            site.selected.update(bundle)
            paid.update(slot_key(deployment_id, name, version) for name, version in bundle.items())

    return [make_upgrade(state, site.deployment.deployment_id, package, version)
            for site in sites for package, version in site.selected.items()]
