"""Choose feasible Stage 1 upgrades by their combined effect on fleet risk."""

from bisect import bisect_left
from itertools import accumulate
from operator import and_, xor
from time import monotonic

from .contract import version_text
from .domain import weight


class PackageOptions:
    """Advisory membership at every released version of a package."""

    def __init__(self, versions, advisories):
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
        self.common_after = list(accumulate(reversed(self.affected), and_))[::-1]
        newest_by_mask = {}
        for index, mask in enumerate(self.affected):
            newest_by_mask[mask] = index
        self.distinct_targets = sorted(newest_by_mask.values(), reverse=True)
        self.target_positions = {target: i for i, target in enumerate(self.distinct_targets)}
        self.latest_closer = {}

    def closing_target(self, current):
        """Find the newest upgrade that closes any currently open exposure."""
        if current not in self.latest_closer:
            open_mask = self.affected[current]
            lo, hi = current + 1, len(self.versions)
            while lo < hi:
                mid = (lo + hi) // 2
                if open_mask & ~self.common_after[mid]:
                    lo = mid + 1
                else:
                    hi = mid
            self.latest_closer[current] = lo - 1 if lo > current + 1 else None
        return self.latest_closer[current]


def members(mask):
    while mask:
        bit = mask & -mask
        yield bit.bit_length() - 1
        mask ^= bit


def best_target(options, current, fallback, deployment, day, cutoff):
    active = options.affected[current]
    if not options.affected[fallback]:
        # A subsequent version that reopens an advisory cannot beat zero risk.
        removed = 0
        for i in members(active):
            advisory = options.advisories[i]
            removed += weight(deployment, advisory, deployment.exposures[advisory.advisory_id], day)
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
                old_weights[i] = weight(
                    deployment, advisory, deployment.exposures[advisory.advisory_id], day,
                )
            score += old_weights[i]
        for i in members(affected & ~active):
            if i not in new_weights:
                advisory = options.advisories[i]
                exploited = advisory.exploited_day is not None and advisory.exploited_day <= day
                new_weights[i] = deployment.criticality * advisory.severity * (10 if exploited else 1)
            score -= new_weights[i]
        if best_score is None or score > best_score:
            best_score, best = score, target
    return best_score if best_score is not None else 0, best


def plan_upgrades(state, day, slots):
    if not slots:
        return []
    cutoff = monotonic() + 0.350
    weekday = day % 7
    packages = {}
    feasible = []
    for deployment in state.deployments.values():
        if weekday not in deployment.windows or not deployment.exposures:
            continue
        for package, version in deployment.packages.items():
            advisories = state.advisories_by_package.get(package)
            if not advisories:
                continue
            if package not in packages:
                packages[package] = PackageOptions(state.releases[package], advisories.values())
            options = packages[package]
            current = options.indices[version]
            target = options.closing_target(current)
            if target is not None:
                feasible.append((deployment, package, options, current, target))

    scarce = len(feasible) > slots
    upgrades = []
    for deployment, package, options, current, target in feasible:
        priority = 0
        if monotonic() < cutoff and (scarce or options.affected[target]):
            priority, target = best_target(options, current, target, deployment, day, cutoff)
        upgrades.append((-priority, deployment.deployment_id, package, options.versions[target]))
    return [
        {"deployment_id": deployment_id, "package": package, "version": version_text(version)}
        for _, deployment_id, package, version in sorted(upgrades)[:slots]
    ]
