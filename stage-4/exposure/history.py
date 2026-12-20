"""Read projections indexed by accepted day and rebuilt from the durable journal."""

from bisect import bisect_right
from collections import defaultdict


class Timeline:
    def __init__(self):
        self.days = []
        self.values = []

    def record(self, day, value):
        if self.days and self.days[-1] == day:
            self.values[-1] = value
        else:
            self.days.append(day)
            self.values.append(value)

    def at(self, day):
        position = bisect_right(self.days, day)
        return self.values[position - 1] if position else None


class FleetHistory:
    def __init__(self):
        self.deployments = defaultdict(Timeline)
        self.exposures = defaultdict(dict)

    def record_deployment(self, day, deployment):
        self.deployments[deployment.deployment_id].record(day, deployment)

    def record_exposure(self, day, deployment_id, advisory_id, exposure):
        timelines = self.exposures[deployment_id]
        if advisory_id not in timelines:
            timelines[advisory_id] = Timeline()
        timelines[advisory_id].record(day, exposure)

    def exposures_at(self, deployment_id, day):
        for identifier, timeline in self.exposures.get(deployment_id, {}).items():
            exposure = timeline.at(day)
            if exposure is not None:
                yield identifier, exposure
