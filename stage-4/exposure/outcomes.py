"""Estimate execution from the last few recorded plans and observed scans."""

from bisect import bisect_right
from collections import defaultdict

from .versions import package_key, parse_version


class ExecutionOutcomes:
    def __init__(self, state, day):
        self.team_factors = {}
        self.awaiting_scan = {}
        evidence = defaultdict(lambda: [3.0, 0.0])
        newer_attempt = {}
        for age in range(1, min(6, day) + 1):
            planned_day = day - age
            plan = state.plans.get(planned_day)
            if not plan or not plan["upgrades"]:
                continue
            attempted_at = planned_day, state.plan_sequences[planned_day]
            sites = {}
            reports = {}
            for upgrade in plan["upgrades"]:
                deployment_id = upgrade["deployment_id"]
                package = package_key(upgrade)
                pair = deployment_id, package
                next_attempt = newer_attempt.get(pair)
                newer_attempt[pair] = attempted_at
                if deployment_id not in reports:
                    scans = state.history.scans.get(deployment_id)
                    index = bisect_right(scans.moments, attempted_at) if scans else 0
                    reports[deployment_id] = ((scans.moments[index], scans.values[index].packages)
                                              if scans and index < len(scans.moments) else None)
                report = reports[deployment_id]
                target = parse_version(package[0], upgrade["version"])
                if report is None:
                    if next_attempt is not None:
                        continue
                    if age <= 3:
                        self.awaiting_scan[pair] = target, age
                    outcome = 0
                else:
                    observed_at, packages = report
                    installed = packages.get(package)
                    if installed is None or (next_attempt is not None and observed_at > next_attempt):
                        continue
                    outcome = 2 if installed.identity >= target else 1
                sites[deployment_id] = max(outcome, sites.get(deployment_id, 0))

            cohorts = defaultdict(lambda: [0, 0, 0])
            for deployment_id, outcome in sites.items():
                cohorts[state.deployments[deployment_id].team_id][outcome] += 1
            recency = 0.55 ** (age - 1)
            for team, (unreported, failed, successful) in cohorts.items():
                # No scan is ambiguous. Several silent deployments on the same
                # team are stronger evidence than one delayed report.
                silence_weight = 0.7 if unreported >= 3 and not successful else 0.2
                counts = evidence[team]
                counts[0] += successful * recency
                counts[1] += (failed + silence_weight * unreported) * recency

        for team, (positive, negative) in evidence.items():
            self.team_factors[team] = max(250, round(1000 * positive / (positive + negative)))

    def value(self, deployment, package, target, gain):
        factor = self.team_factors.get(deployment.team_id, 1000)
        pending = self.awaiting_scan.get((deployment.deployment_id, package))
        if pending is not None and gain > 0:
            previous_target, age = pending
            if target <= previous_target:
                # A newer report can confirm progress. Until then, competing
                # upgrades get first use of a slot that may already be spent.
                factor = factor * (350 + 150 * age) // 1000
            else:
                factor = factor * 800 // 1000
        return gain * factor // 1000
