"""Event-day indexes with an independent accepted-request cutoff."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass


class Timeline:
    def __init__(self):
        self.moments = []
        self.values = []

    def record(self, day, sequence, value):
        moment = day, sequence
        if not self.moments or self.moments[-1] < moment:
            self.moments.append(moment)
            self.values.append(value)
        else:
            index = bisect_right(self.moments, moment)
            self.moments.insert(index, moment)
            self.values.insert(index, value)

    def before(self, index, cutoff):
        index -= 1
        while index >= 0 and self.moments[index][1] > cutoff:
            index -= 1
        return index

    def index_at(self, day, cutoff):
        return self.before(bisect_right(self.moments, (day, cutoff)), cutoff)

    def at(self, day, cutoff):
        index = self.index_at(day, cutoff)
        return self.values[index] if index >= 0 else None


@dataclass(frozen=True, slots=True)
class Scan:
    day: int
    packages: dict
    via: dict


class InstalledTimeline:
    """Range membership over the observed versions of a single package."""

    def __init__(self, scans, scan_index, package, cutoff):
        self.moments = []
        self.coverage = {}
        positions = defaultdict(int)
        previous = None
        for index in range(scan_index + 1):
            moment = scans.moments[index]
            if moment[1] > cutoff:
                continue
            installed = scans.values[index].packages.get(package)
            version = installed.identity if installed is not None else None
            if version == previous:
                continue
            if version is not None:
                positions[version] |= 1 << len(self.moments)
            self.moments.append(moment)
            previous = version

        self.versions = sorted(positions)
        self.prefix = [0]
        for version in self.versions:
            self.prefix.append(self.prefix[-1] | positions[version])

    def affected_positions(self, ranges):
        if ranges not in self.coverage:
            affected = 0
            for introduced, fixed in ranges:
                lower = 0 if introduced is None else bisect_left(self.versions, introduced)
                upper = len(self.versions) if fixed is None else bisect_left(self.versions, fixed)
                # A scan has only one installed version, so prefix bitsets are disjoint by version.
                affected |= self.prefix[upper] ^ self.prefix[lower]
            self.coverage[ranges] = affected
        return self.coverage[ranges]


class FleetHistory:
    def __init__(self):
        self.settings = defaultdict(Timeline)
        self.scans = defaultdict(Timeline)
        self.advisories = defaultdict(Timeline)
        self.high_days = []
        self.high_sequences = []

    def advance(self, day, sequence):
        self.high_days.append(day)
        self.high_sequences.append(sequence)

    def cutoff(self, known, sequence):
        index = bisect_right(self.high_days, known)
        return self.high_sequences[index] - 1 if index < len(self.high_days) else sequence

    @staticmethod
    def opening(installed, advisory, revision_index, cutoff):
        """Find the start of continuous coverage across successive revisions."""
        opened_day = None
        scan_index = len(installed.moments) - 1
        while scan_index >= 0 and revision_index >= 0:
            revision = advisory.values[revision_index]
            affected = installed.affected_positions(revision.ranges)
            if revision.withdrawn_day is not None or not affected & (1 << scan_index):
                break
            revision_moment = advisory.moments[revision_index]
            last_gap = (~affected & ((1 << (scan_index + 1)) - 1)).bit_length() - 1
            if revision_index == 0:
                return max(revision_moment[0], installed.moments[last_gap + 1][0])
            preceding_scan = bisect_left(installed.moments, revision_moment) - 1
            if last_gap >= preceding_scan:
                # Coverage started after the revision, at the scan following the gap.
                return installed.moments[last_gap + 1][0]
            opened_day = revision_moment[0]
            scan_index = preceding_scan
            revision_index = advisory.before(revision_index, cutoff)
        return opened_day
