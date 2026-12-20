"""Stage 1 patch selection policy."""

from bisect import bisect_right

from .contract import version_text
from .domain import weight


def plan_upgrades(state, day, slots):
    """Implement §14 using only the released versions and current fleet state."""
    if not slots:
        return []
    weekday = day % 7
    eligible = []
    closing_versions = {}
    for deployment_id, deployment in state.deployments.items():
        if weekday not in deployment.windows:
            continue
        for advisory_id, exposure in deployment.exposures.items():
            advisory = state.advisories[advisory_id]
            package = advisory.package
            current = deployment.packages[package]
            cache_key = (advisory_id, current)
            if cache_key not in closing_versions:
                releases = state.releases[package]
                start = bisect_right(releases, current)
                closing_versions[cache_key] = next(
                    (version for version in releases[start:] if not advisory.affects(version)), None
                )
            target = closing_versions[cache_key]
            if target is not None:
                eligible.append((-weight(deployment, advisory, exposure, day), deployment_id, advisory_id, package, target))
    upgrades = []
    selected = set()
    for _, deployment_id, _, package, version in sorted(eligible):
        pair = (deployment_id, package)
        if pair in selected:
            continue
        selected.add(pair)
        upgrades.append({"deployment_id": deployment_id, "package": package, "version": version_text(version)})
        if len(upgrades) == slots:
            break
    return upgrades
