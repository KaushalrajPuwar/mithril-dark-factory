"""Choose feasible upgrades by their combined effect on fleet risk."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from itertools import accumulate
from math import exp
from operator import and_, xor
from time import monotonic

from .domain import Exposure


class PackageOptions:
    """Advisory membership at every released version of a package."""

    def __init__(self, versions, advisories, yanked):
        self.versions = versions
        self.advisories = tuple(advisories)
        self.indices = {version: i for i, version in enumerate(versions)}
        changes = [0] * (len(versions) + 1)
        for i, advisory in enumerate(self.advisories):
            intervals = []
            for low, high in advisory.ranges:
                first = bisect_left(versions, low) if low is not None else 0
                stop = bisect_left(versions, high) if high is not None else len(versions)
                if first < stop:
                    intervals.append((first, stop))
            # Merge overlap before toggling. Each advisory occupies just one bit.
            end = -1
            bit = 1 << i
            for first, stop in sorted(intervals):
                if first > end:
                    changes[first] ^= bit
                elif stop > end:
                    changes[end] ^= bit
                if stop > end:
                    changes[stop] ^= bit
                    end = stop

        self.affected = list(accumulate(changes[:-1], xor))
        self.targets = [index for index, version in enumerate(versions) if version not in yanked]
        self.common_after = list(accumulate((self.affected[i] for i in reversed(self.targets)), and_))[::-1]
        newest_by_mask = {}
        for index in self.targets:
            newest_by_mask[self.affected[index]] = index
        self.distinct_targets = sorted(newest_by_mask.values(), reverse=True)
        self.target_positions = {target: i for i, target in enumerate(self.distinct_targets)}
        self.latest_closer = {}

    def closing_target(self, current):
        """Find the newest upgrade that closes any currently open exposure."""
        if current not in self.latest_closer:
            open_mask = self.affected[current]
            first = bisect_right(self.targets, current)
            lo, hi = first, len(self.targets)
            while lo < hi:
                mid = (lo + hi) // 2
                if open_mask & ~self.common_after[mid]:
                    lo = mid + 1
                else:
                    hi = mid
            self.latest_closer[current] = self.targets[lo - 1] if lo > first else None
        return self.latest_closer[current]


def members(mask):
    while mask:
        bit = mask & -mask
        yield bit.bit_length() - 1
        mask ^= bit


class RiskForecast:
    """Expected exposure burden until backlogged upgrades can typically be revisited."""

    def __init__(self, day, backlog):
        self.day = day
        self.horizon = min(28, 7 + 2 * backlog)
        self.prefixes = {}
        self.costs = {}
        # A fixed prior for uncertainty in when a reported likelihood may materialize.
        self.cumulative_hazard = tuple(1 - exp(-offset / 10) for offset in range(self.horizon))

    def multipliers(self, advisory):
        if advisory.exploited_day is not None and advisory.exploited_day <= self.day:
            return [10000] * self.horizon
        likelihood = advisory.likelihood
        if likelihood == 0:
            return [1000] * self.horizon
        age = min(1000, max(0, self.day - advisory.published_day))
        remaining = likelihood * exp(-age / 10)
        probability = remaining / (1000 - likelihood + remaining)
        return [1000 + round(9000 * probability * risk) for risk in self.cumulative_hazard]

    def cost(self, advisory, fix_by):
        on_time = min(self.horizon, max(0, fix_by - self.day + 1))
        key = (advisory.advisory_id, on_time)
        if key not in self.costs:
            if advisory.advisory_id not in self.prefixes:
                self.prefixes[advisory.advisory_id] = tuple(
                    accumulate(self.multipliers(advisory), initial=0)
                )
            prefix = self.prefixes[advisory.advisory_id]
            self.costs[key] = advisory.severity * (prefix[-1] + 4 * (prefix[-1] - prefix[on_time]))
        return self.costs[key]


def best_target(options, current, fallback, deployment, forecast, cutoff):
    active = options.affected[current]
    if not options.affected[fallback]:
        # The newest risk-free closing target is optimal on every forecast day.
        removed = 0
        for i in members(active):
            advisory = options.advisories[i]
            removed += forecast.cost(advisory, deployment.exposures[advisory.advisory_id].fix_by)
        return removed, fallback

    old_weights = {}
    new_weights = {}
    best_score, best = None, fallback
    position = options.target_positions[fallback]
    for choice in range(position, len(options.distinct_targets)):
        target = options.distinct_targets[choice]
        if target <= current or (target < fallback and monotonic() >= cutoff):
            break
        affected = options.affected[target]
        closed = active & ~affected
        if not closed:
            continue
        score = 0
        for i in members(closed):
            if i not in old_weights:
                advisory = options.advisories[i]
                old_weights[i] = forecast.cost(
                    advisory, deployment.exposures[advisory.advisory_id].fix_by,
                )
            score += old_weights[i]
        for i in members(affected & ~active):
            if i not in new_weights:
                advisory = options.advisories[i]
                deadline = Exposure.open(forecast.day, advisory.severity).fix_by
                new_weights[i] = forecast.cost(advisory, deadline)
            score -= new_weights[i]
        if best_score is None or score > best_score:
            best_score, best = score, target
    return best_score if best_score is not None else 0, best


def slot_key(deployment_id, package, target):
    return package, deployment_id if package[0] == "plain" else target


def feasible_pairs(state, day):
    packages = {}
    for deployment in state.deployments.values():
        if not deployment.exposures or not deployment.eligible(day):
            continue
        for package, version in deployment.packages.items():
            advisories = state.advisories_by_package.get(package)
            if not advisories:
                continue
            if package not in packages:
                packages[package] = PackageOptions(
                    state.releases[package], advisories.values(), state.yanked.get(package, ()),
                )
            options = packages[package]
            current = options.indices[version.identity]
            target = options.closing_target(current)
            if target is not None:
                yield deployment, package, options, current, target


def plan_upgrades(state, day, slots):
    if not slots:
        return []
    cutoff = monotonic() + 0.350
    weekday = day % 7
    feasible = list(feasible_pairs(state, day))
    backlog = (len(feasible) + slots - 1) // slots
    forecast = RiskForecast(day, backlog)
    wait_by_deployment = {}
    groups = defaultdict(list)
    scores = defaultdict(int)
    alternatives = []
    for deployment, package, options, current, fallback in feasible:
        priority = 0
        target = fallback
        if monotonic() < cutoff and (backlog > 1 or options.affected[target]):
            priority, target = best_target(options, current, target, deployment, forecast, cutoff)
            if deployment.deployment_id not in wait_by_deployment:
                gap = min((window - weekday - 1) % 7 + 1 for window in deployment.windows)
                # A rare maintenance day matters most when capacity could otherwise catch up.
                wait_by_deployment[deployment.deployment_id] = 1000 + 1000 * (gap - 1) // (gap + backlog)
            priority *= deployment.criticality * wait_by_deployment[deployment.deployment_id]
        deployment_id = deployment.deployment_id
        version = options.versions[target]
        group = slot_key(deployment_id, package, version)
        groups[group].append((deployment_id, package, version))
        scores[group] += priority
        if target != fallback:
            alternatives.append((deployment_id, package, options.versions[fallback]))

    upgrades = []
    selected = set()
    paid = set()

    def add(deployment_id, package, version):
        pair = deployment_id, package
        group = slot_key(deployment_id, package, version)
        if pair in selected or (len(paid) == slots and group not in paid):
            return
        paid.add(group)
        selected.add(pair)
        ecosystem, name = package
        upgrades.append({
            "deployment_id": deployment_id, "ecosystem": ecosystem, "package": name,
            "version": state.release_text[package][version],
        })

    for group in sorted(groups, key=scores.__getitem__, reverse=True):
        if len(paid) == slots:
            break
        for upgrade in groups[group]:
            add(*upgrade)
    for upgrade in alternatives:
        add(*upgrade)

    # Extend already paid groups to installations that picked a different target.
    paid_targets = defaultdict(list)
    for package, version in paid:
        if package[0] != "plain":
            paid_targets[package].append(version)
    for versions in paid_targets.values():
        versions.sort(reverse=True)
    for deployment, package, options, current, _ in feasible:
        if (deployment.deployment_id, package) in selected:
            continue
        for version in paid_targets.get(package, ()):
            target = options.indices[version]
            if target <= current or monotonic() >= cutoff:
                break
            if options.affected[current] & ~options.affected[target]:
                add(deployment.deployment_id, package, version)
                break
    return upgrades
