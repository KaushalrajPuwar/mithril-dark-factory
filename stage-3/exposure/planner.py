"""Choose feasible upgrades by their combined effect on fleet risk."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from heapq import heapify, heappop, heappush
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

        self.changes = changes
        self.affected = list(accumulate(changes[:-1], xor))
        self.coverage_boundaries = [i for i, delta in enumerate(changes[:-1]) if delta]
        self.targets = [index for index, version in enumerate(versions) if version not in yanked]
        self.common_after = list(accumulate((self.affected[i] for i in reversed(self.targets)), and_))[::-1]
        newest_by_mask = {}
        for index in self.targets:
            newest_by_mask[self.affected[index]] = index
        self.distinct_targets = sorted(newest_by_mask.values(), reverse=True)
        self.target_positions = {target: i for i, target in enumerate(self.distinct_targets)}
        self.latest_closer = {}
        self.active_members = {}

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
        self.opening_costs = {}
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

    def opening_cost(self, advisory):
        if advisory.advisory_id not in self.opening_costs:
            deadline = Exposure.open(self.day, advisory.severity).fix_by
            self.opening_costs[advisory.advisory_id] = self.cost(advisory, deadline)
        return self.opening_costs[advisory.advisory_id]


def target_scores(options, current, fallback, indices, deadlines, forecast, cutoff):
    """Compute the net loss avoided by each distinct closing target on this installation."""
    active = options.affected[current]
    old_weights = {i: forecast.cost(options.advisories[i], deadline)
                   for i, deadline in zip(indices, deadlines)}
    if fallback == options.targets[-1] and not options.affected[fallback]:
        # A risk-free latest release dominates all lower targets for the whole package.
        return [(fallback, sum(old_weights.values()))]

    if len(options.distinct_targets) > 64:
        return sweep_scores(options, current, fallback, old_weights, forecast, cutoff)

    scores = []
    position = options.target_positions[fallback]
    for choice in range(position, len(options.distinct_targets)):
        target = options.distinct_targets[choice]
        if target <= current:
            break
        if scores and monotonic() >= cutoff:
            return scores
        affected = options.affected[target]
        closed = active & ~affected
        if closed:
            removed = sum(old_weights[i] for i in members(closed))
            introduced = sum(forecast.opening_cost(options.advisories[i]) for i in members(affected & ~active))
            scores.append((target, removed - introduced))
    return scores


def sweep_scores(options, current, fallback, old_weights, forecast, cutoff):
    """Update the projected total at a range boundary instead of rescoring each exposure."""
    active = options.affected[current]
    weights = [old_weights[i] if active & (1 << i) else forecast.opening_cost(advisory)
               for i, advisory in enumerate(options.advisories)]
    present = options.affected[fallback]
    total = sum(weights[i] for i in members(present))
    holding = sum(old_weights.values())
    scores = []
    for target in range(fallback, current, -1):
        present = options.affected[target]
        if target in options.target_positions and active & ~present:
            scores.append((target, holding - total))
        if target % 32 == 0 and monotonic() >= cutoff:
            return scores
        # Walking backward removes the bits that opened at this index and restores
        # the bits that closed here. Both released and yanked indices can change coverage.
        for i in members(options.changes[target]):
            total += -weights[i] if present & (1 << i) else weights[i]
    return scores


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


def allocate_groups(groups, slots, cutoff):
    """Buy slots by additional benefit, allowing an installation to switch paid groups."""
    batches = list(groups.values())
    queue = [(-sum(score for _, _, score in links), i) for i, links in enumerate(batches)]
    heapify(queue)
    choices = {}
    weights = defaultdict(int)
    while queue and slots and monotonic() < cutoff:
        bound, i = heappop(queue)
        links = batches[i]
        # Benefits can only diminish after buying a batch, so the heap need only refresh
        # apparently competitive groups. Reassign a deployment only for positive gain.
        gain = sum(score - weights[row] for row, _, score in links if score > weights[row])
        if gain <= 0:
            continue
        if gain < -bound:
            heappush(queue, (-gain, i))
            continue
        for row, target, score in links:
            if score > weights[row]:
                weights[row] = score
                choices[row] = target
        slots -= 1
    return choices


@dataclass(slots=True)
class Cohort:
    rows: list[int]
    indices: tuple[int, ...]
    deadlines: tuple[int, ...]
    scale: int = 0


def installation_cohorts(feasible, day, backlog):
    """Collapse installations that can join the same batches with proportional scores."""
    cohorts = {}
    wait_by_deployment = {}
    for i, (deployment, package, options, current, _) in enumerate(feasible):
        mask = options.affected[current]
        if mask not in options.active_members:
            options.active_members[mask] = tuple(members(mask))
        indices = options.active_members[mask]
        deadlines = tuple(deployment.exposures[options.advisories[j].advisory_id].fix_by for j in indices)
        # Releases within one unchanged membership run cannot close any current exposure.
        # A later target that closes an exposure is therefore newer than every cohort member.
        identity = deployment.deployment_id if package[0] == "plain" else (
            bisect_right(options.coverage_boundaries, current), deadlines,
        )
        key = package, identity
        if key not in cohorts:
            cohorts[key] = Cohort([], indices, deadlines)
        cohort = cohorts[key]
        cohort.rows.append(i)
        if deployment.deployment_id not in wait_by_deployment:
            gap = min((window - day - 1) % 7 + 1 for window in deployment.windows)
            wait_by_deployment[deployment.deployment_id] = 1000 + 1000 * (gap - 1) // (gap + backlog)
        cohort.scale += deployment.criticality * wait_by_deployment[deployment.deployment_id]
    return list(cohorts.values())


def preventive_upgrades(state, day, slots, paid, planned, indexes, cutoff):
    """Use safe newer releases while there is time and no reactive work to displace."""
    groups = defaultdict(list)
    scores = defaultdict(int)
    recent_risk = {}
    upgrades = []
    fully_booked = len(paid) == slots
    paid_packages = {package for package, _ in paid if package[0] != "plain"}
    for deployment in state.deployments.values():
        if monotonic() >= cutoff:
            break
        if not deployment.eligible(day):
            continue
        for package, installed in deployment.packages.items():
            if (deployment.deployment_id, package) in planned:
                continue
            advisories = state.advisories_by_package.get(package)
            if not advisories or (fully_booked and package not in paid_packages):
                continue
            options = indexes.get(package)
            if options is None:
                options = indexes[package] = PackageOptions(
                    state.releases[package], advisories.values(), state.yanked.get(package, ()),
                )
            if not options.targets:
                continue
            target = options.targets[-1]
            current = options.indices[installed.identity]
            if target <= current or options.affected[target] or options.affected[current]:
                continue
            version = options.versions[target]
            group = slot_key(deployment.deployment_id, package, version)
            if group in paid:
                upgrades.append(make_upgrade(state, deployment.deployment_id, package, version))
            elif not fully_booked:
                if package not in recent_risk:
                    recent_risk[package] = sum(
                        item.severity * (1000 + 9 * item.likelihood) // (7 + day - item.published_day)
                        for item in advisories.values()
                    )
                priority = recent_risk[package] * deployment.criticality * min(target - current, 8)
                scores[group] += priority
                groups[group].append((deployment.deployment_id, package, version))
    for group in sorted(groups, key=scores.__getitem__, reverse=True):
        if len(paid) == slots or monotonic() >= cutoff:
            break
        paid.add(group)
        upgrades.extend(make_upgrade(state, deployment_id, package, version)
                        for deployment_id, package, version in groups[group])
    return upgrades


def make_upgrade(state, deployment_id, package, version):
    ecosystem, name = package
    return {"deployment_id": deployment_id, "ecosystem": ecosystem, "package": name,
            "version": state.release_text[package][version]}


def plan_upgrades(state, day, slots):
    if not slots:
        return []
    started = monotonic()
    cutoff = started + 0.350
    scoring_cutoff = started + 0.270
    feasible = list(feasible_pairs(state, day))
    backlog = (len(feasible) + slots - 1) // slots
    forecast = RiskForecast(day, backlog)
    cohorts = installation_cohorts(feasible, day, backlog)
    groups = defaultdict(list)
    preferred = {}
    for i, cohort in enumerate(cohorts):
        if monotonic() >= scoring_cutoff:
            break
        deployment, package, options, current, fallback = feasible[cohort.rows[0]]
        choices = target_scores(options, current, fallback, cohort.indices, cohort.deadlines,
                                forecast, scoring_cutoff)
        target, _ = max(choices, key=lambda choice: (choice[1], choice[0]))
        for row in cohort.rows:
            preferred[row] = target
        for version, score in choices:
            if score > 0 and (package[0] != "plain" or version == target):
                group = slot_key(deployment.deployment_id, package, options.versions[version])
                groups[group].append((i, version, score * cohort.scale))

    selected = {row: target for i, target in allocate_groups(groups, slots, cutoff).items()
                for row in cohorts[i].rows}
    paid = {slot_key(feasible[i][0].deployment_id, feasible[i][1], feasible[i][2].versions[target])
            for i, target in selected.items()}

    # Complete rule 4 without relying on the expensive search finishing. Each fallback was
    # computed from exact range membership and is feasible at the start of the plan.
    for i, (deployment, package, options, _, fallback) in enumerate(feasible):
        if i in selected:
            continue
        target = preferred.get(i, fallback)
        group = slot_key(deployment.deployment_id, package, options.versions[target])
        if len(paid) < slots or group in paid:
            selected[i] = target
            paid.add(group)

    upgrades = []
    planned = set()
    for i, target in selected.items():
        deployment, package, options, _, _ = feasible[i]
        planned.add((deployment.deployment_id, package))
        upgrades.append(make_upgrade(state, deployment.deployment_id, package, options.versions[target]))
    indexes = {package: options for _, package, options, _, _ in feasible}
    upgrades.extend(preventive_upgrades(state, day, slots, paid, planned, indexes, cutoff))
    return upgrades
