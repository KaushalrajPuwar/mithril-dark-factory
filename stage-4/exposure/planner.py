"""Schedule feasible bundles by their effect on fleet risk and shared slot cost."""

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from heapq import heappop, heappush
from itertools import accumulate
from math import exp
from operator import xor
from time import monotonic

from .dependencies import DeploymentOptions, ReleaseClasses, slot_key
from .domain import Exposure, weight
from .outcomes import ExecutionOutcomes


class PackageRisk:
    def __init__(self, advisory_rows, releases, yanked):
        self.advisories = tuple(advisory_rows)
        self.affected = self.coverage(releases)
        self.scores = {}
        newest = next((version for version in reversed(releases) if version not in yanked), None)
        self.safe_latest = newest if newest is not None and not self.mask(newest) else None

    def mask(self, version):
        return self.affected[version]

    def coverage(self, versions):
        """Build all release masks by sweeping the union of each advisory's ranges."""
        deltas = [0] * (len(versions) + 1)
        for index, advisory in enumerate(self.advisories):
            starts_and_stops = []
            for introduced, fixed in advisory.ranges:
                start = 0 if introduced is None else bisect_left(versions, introduced)
                stop = len(versions) if fixed is None else bisect_left(versions, fixed)
                if start < stop:
                    starts_and_stops.append((start, stop))
            bit = 1 << index
            merged_stop = -1
            for start, stop in sorted(starts_and_stops):
                if start > merged_stop:
                    deltas[start] ^= bit
                elif stop > merged_stop:
                    deltas[merged_stop] ^= bit
                if stop > merged_stop:
                    deltas[stop] ^= bit
                    merged_stop = stop
        return dict(zip(versions, accumulate(deltas, xor)))


class Forecast:
    """Expected severity weighted by exploit risk and deadline over a short horizon."""

    def __init__(self, day, outcomes):
        self.day = day
        self.outcomes = outcomes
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
    def __init__(self, state, deployment, forecast, packages, classes, accepted):
        self.deployment = deployment
        self.options = DeploymentOptions(state, deployment, classes)
        self.forecast = forecast
        self.packages = packages
        self.accepted = accepted
        self.selected = {}
        self.scores = {}
        self.closers = {}
        next_window = next((offset for offset in range(1, 22) if deployment.eligible(forecast.day + offset)), 22)
        self.horizon = 7 + next_window

    def unaccepted_mask(self, risk, affected):
        if not self.accepted:
            return affected
        return sum(1 << index for index in members(affected)
                   if risk.advisories[index].advisory_id not in self.accepted)

    def impacts(self, package):
        if package not in self.scores:
            risk = self.packages.get(package)
            if risk is None:
                self.scores[package] = {}
                return self.scores[package]
            installed = self.options.current[package]
            current = risk.mask(installed)
            actionable = self.unaccepted_mask(risk, current)
            open_indices = tuple(members(actionable))
            deadlines = tuple(self.deployment.exposures[risk.advisories[index].advisory_id].fix_by
                              for index in open_indices)
            key = installed, actionable, deadlines, self.horizon
            if key not in risk.scores:
                active = {index: self.forecast.cost(risk.advisories[index], deadline, self.horizon)
                          for index, deadline in zip(open_indices, deadlines)}
                by_mask = {}
                impacts = {}
                for version in self.options.targets(package):
                    affected = risk.mask(version)
                    if affected not in by_mask:
                        closed = actionable & ~affected
                        benefit = sum(active[index] for index in members(closed))
                        introduced = sum(self.forecast.hypothetical(risk.advisories[index], self.horizon)
                                         for index in members(affected & ~current))
                        by_mask[affected] = bool(closed), benefit - introduced
                    impacts[version] = by_mask[affected]
                risk.scores[key] = impacts
            self.scores[package] = risk.scores[key]
        return self.scores[package]

    def benefit(self, bundle):
        return self.deployment.criticality * sum(
            self.forecast.outcomes.value(self.deployment, package, version, impacts[version][1])
            for package, version in bundle.items() if (impacts := self.impacts(package))
        )

    def clear_benefit(self, package, target):
        risk = self.packages[package]
        current = self.unaccepted_mask(risk, risk.mask(self.options.current[package]))
        raw_gain = sum(self.forecast.cost(
            risk.advisories[index], self.deployment.exposures[risk.advisories[index].advisory_id].fix_by,
            self.horizon,
        ) for index in members(current))
        return self.deployment.criticality * self.forecast.outcomes.value(
            self.deployment, package, target, raw_gain,
        )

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
        current = self.unaccepted_mask(risk, risk.mask(self.options.current[package]))
        return (version for version in reversed(self.options.targets(package)) if current & ~risk.mask(version))


@dataclass(slots=True)
class Batch:
    slots: frozenset
    choices: list
    gain: int
    independent: bool = False
    revision: int = 0


def make_upgrade(state, deployment_id, package, version):
    ecosystem, name = package
    return {"deployment_id": deployment_id, "ecosystem": ecosystem, "package": name,
            "version": state.release_text[package][version]}


def unconstrained_latest(state, day, slots, forecast):
    """When a common safe release dominates, each purchase covers a disjoint group."""
    targets = {}
    gains = defaultdict(int)
    purchases = defaultdict(list)
    for deployment in state.deployments.values():
        if not deployment.exposures or not deployment.eligible(day):
            continue
        deployment_id = deployment.deployment_id
        next_window = next((offset for offset in range(1, 22) if deployment.eligible(day + offset)), 22)
        package_gains = defaultdict(int)
        for advisory_id, exposure in deployment.exposures.items():
            if state.accepted_until(deployment_id, advisory_id, day) is not None:
                continue
            advisory = state.advisories[advisory_id]
            package = advisory.package
            if package not in targets:
                yanked = state.yanked.get(package, ())
                newest = next((version for version in reversed(state.releases[package]) if version not in yanked), None)
                if newest is not None and any(item.withdrawn_day is None and item.affects(newest)
                                              for item in state.advisories_by_package[package].values()):
                    return None
                targets[package] = newest
            newest = targets[package]
            if newest is not None and newest > deployment.packages[package].identity:
                package_gains[package] += 1 + forecast.cost(advisory, exposure.fix_by, 7 + next_window)
        for package, gain in package_gains.items():
            newest = targets[package]
            group = slot_key(deployment_id, package, newest)
            gains[group] += forecast.outcomes.value(deployment, package, newest, gain) * deployment.criticality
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
        valid = batch.choices if batch.independent else [
            (site, bundle, gain) for site, bundle, gain in batch.choices
            if not site.selected or (site.selected.keys().isdisjoint(bundle)
                                     and (not site.options.declarations or
                                          site.options.first_violation(site.selected | bundle) is None))
        ]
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


def advance_safe_versions(sites, slots, paid, collect_more, time_left):
    """Use spare capacity for directly compatible releases with no known exposure."""
    groups = defaultdict(list)
    if not sites:
        return
    connected = sites[0].options.release_classes.neighbors
    for site in sites:
        if not collect_more():
            break
        local = site.options
        for package, installed in local.current.items():
            risk = site.packages.get(package)
            if risk is None or package in site.selected:
                continue
            newest = risk.safe_latest
            if newest is None or newest <= installed:
                continue
            bundle = {package: newest}
            if package in connected and local.first_violation(site.selected | bundle) is not None:
                continue
            immediately = site.clear_benefit(package, newest)
            # With no current exposure, prefer advancing installations of packages
            # that have seen more advisories and have fallen further behind.
            preventive = min(5, len(local.targets(package))) * len(risk.advisories) * site.deployment.criticality
            gain = immediately or site.forecast.outcomes.value(site.deployment, package, newest, preventive)
            group = slot_key(local.deployment_id, package, newest)
            groups[group].append((site, bundle, gain))
    batches = [Batch(frozenset((key,)), choices, sum(gain for _, _, gain in choices), independent=key[0] not in connected)
               for key, choices in groups.items()]
    buy_batches(batches, slots, paid, time_left)


def plan_upgrades(state, day, slots):
    if not slots:
        return []
    started = monotonic()
    forecast = Forecast(day, ExecutionOutcomes(state, day))
    if not state.requirements:
        simple = unconstrained_latest(state, day, slots, forecast)
        if simple is not None:
            return simple

    collect_until = started + .075
    cutoff = started + .120

    def time_left():
        return monotonic() < cutoff

    def collect_more():
        return monotonic() < collect_until

    package_risk = {
        package: PackageRisk((item for item in rows.values() if item.withdrawn_day is None),
                             state.releases.get(package, ()), state.yanked.get(package, ()))
        for package, rows in state.advisories_by_package.items()
    }
    release_classes = ReleaseClasses(state.requirements)
    sites = []
    exposed_sites = defaultdict(list)
    package_weight = defaultdict(int)
    for deployment in state.deployments.values():
        if not deployment.exposures or not deployment.eligible(day):
            continue
        accepted = {identifier for identifier in deployment.exposures
                    if state.acceptances and state.accepted_until(deployment.deployment_id, identifier, day) is not None}
        exposure_weight = defaultdict(int)
        for advisory_id, exposure in deployment.exposures.items():
            if advisory_id in accepted:
                continue
            advisory = state.advisories[advisory_id]
            exposure_weight[advisory.package] += 1 + weight(deployment, advisory, exposure, day)
        if not exposure_weight:
            continue
        site = Site(state, deployment, forecast, package_risk, release_classes, accepted)
        sites.append(site)
        for package, risk in exposure_weight.items():
            package_weight[package] += risk
            exposed_sites[package].append((site, risk))

    # Collect a whole package cohort before moving on to the next one so a time
    # cutoff does not repeatedly give an advantage to the same deployment IDs.
    opportunities = [(site, package) for package in sorted(exposed_sites, key=lambda p: (-package_weight[p], p))
                     for site, _ in sorted(exposed_sites[package], key=lambda entry: -entry[1])]

    connected = release_classes.neighbors
    independent_groups = defaultdict(list)
    ranked = []
    for site, package in opportunities:
        latest = package_risk[package].safe_latest
        if package not in connected and latest is not None:
            if latest > site.options.current[package]:
                key = slot_key(site.deployment.deployment_id, package, latest)
                independent_groups[key].append((site, {package: latest}, 1 + site.clear_benefit(package, latest)))
        else:
            ranked.append((site, package))

    groups = defaultdict(dict)
    paid = set()
    for site, package in ranked:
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
            gain = site.clear_benefit(package, version) if can_clear else site.benefit(bundle)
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
    batches.extend(Batch(frozenset((key,)), choices, sum(gain for _, _, gain in choices), independent=True)
                   for key, choices in independent_groups.items())
    buy_batches(batches, slots, paid, time_left)

    quick_finish = started + .145

    def quick_check():
        return monotonic() < quick_finish

    def spare_candidates():
        return monotonic() < started + .185

    def spare_purchases():
        return monotonic() < started + .215

    tried_safe = False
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
        bundle = site.options.extension(package, site.extension_targets(package), site.selected, paid, remaining,
                                        time_left=None if tried_safe else quick_check)
        if not quick_check() and not tried_safe:
            advance_safe_versions(sites, slots, paid, spare_candidates, spare_purchases)
            tried_safe = True
            remaining = slots - len(paid)
            if not remaining:
                break
            if package in site.selected:
                continue
            bundle = site.options.extension(package, site.extension_targets(package), site.selected, paid, remaining)
        if bundle:
            site.selected.update(bundle)
            paid.update(slot_key(deployment_id, name, version) for name, version in bundle.items())

    return [make_upgrade(state, site.deployment.deployment_id, package, version)
            for site in sites for package, version in site.selected.items()]
