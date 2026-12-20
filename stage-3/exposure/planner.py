"""Rank exposure-closing upgrades and complete plans with coordinated upgrades."""

from collections import defaultdict

from .dependencies import DeploymentOptions, slot_key
from .domain import weight


def make_upgrade(state, deployment_id, package, version):
    ecosystem, name = package
    return {
        "deployment_id": deployment_id,
        "ecosystem": ecosystem,
        "package": name,
        "version": state.release_text[package][version],
    }


def plan_upgrades(state, day, slots):
    if not slots:
        return []

    ranked = []
    options = {}
    for deployment_id, deployment in state.deployments.items():
        if not deployment.exposures or not deployment.eligible(day):
            continue
        options[deployment_id] = DeploymentOptions(state, deployment)
        for advisory_id, exposure in deployment.exposures.items():
            advisory = state.advisories[advisory_id]
            ranked.append((-weight(deployment, advisory, exposure, day), deployment_id, advisory_id))
    ranked.sort()

    selected = defaultdict(dict)
    paid = set()
    upgrades = []

    def add(deployment_id, bundle):
        for package, version in bundle.items():
            selected[deployment_id][package] = version
            paid.add(slot_key(deployment_id, package, version))
            upgrades.append(make_upgrade(state, deployment_id, package, version))

    while True:
        start = len(upgrades)
        for _, deployment_id, advisory_id in ranked:
            advisory = state.advisories[advisory_id]
            choices = selected[deployment_id]
            if advisory.package in choices:
                continue
            version = options[deployment_id].single(advisory, choices, paid, slots - len(paid))
            if version is not None:
                add(deployment_id, {advisory.package: version})
        if len(upgrades) != start:
            continue

        for _, deployment_id, advisory_id in ranked:
            advisory = state.advisories[advisory_id]
            choices = selected[deployment_id]
            if advisory.package in choices:
                continue
            bundle = options[deployment_id].closing_bundle(
                advisory, choices, paid, slots - len(paid), minimum=True,
            )
            if bundle:
                add(deployment_id, bundle)
                break
        else:
            return upgrades
