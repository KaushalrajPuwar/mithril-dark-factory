"""Parse version spellings into sortable, hashable ecosystem identities."""

import re
from functools import lru_cache


ECOSYSTEMS = ("plain", "wren", "heron", "crane")
NUMBER = r"(?:0|[1-9][0-9]{0,8})"
TRIPLE = rf"{NUMBER}(?:\.{NUMBER}){{2}}"
IDENTIFIER = r"[0-9A-Za-z-]+"
IDENTIFIERS = rf"{IDENTIFIER}(?:\.{IDENTIFIER})*"
PLAIN = re.compile(TRIPLE)
WREN = re.compile(rf"({TRIPLE})(?:-({IDENTIFIERS}))?(?:\+{IDENTIFIERS})?")
HERON = re.compile(
    rf"(?:(?P<epoch>{NUMBER})!)?(?P<release>{NUMBER}(?:\.{NUMBER}){{0,4}})"
    rf"(?:(?P<suffix>a|b|rc|\.post|\.dev)(?P<number>{NUMBER}))?"
)
CRANE = re.compile(rf"(?:({NUMBER}):)?([0-9][0-9A-Za-z.+~]*)(?:-([0-9A-Za-z.+~]+))?")
WREN_NUMBER = re.compile(NUMBER)
CRANE_PARTS = re.compile(r"([^0-9]*)([0-9]*)")
SUFFIX_RANK = {".dev": 0, "a": 1, "b": 2, "rc": 3, None: 4, ".post": 5}
CRANE_CHARACTER_RANK = {"~": 0, ".": 128, "+": 129}


def plain(value):
    if PLAIN.fullmatch(value):
        return tuple(map(int, value.split(".")))
    return None


def wren(value):
    match = WREN.fullmatch(value)
    if match is None:
        return None
    release, prerelease = match.groups()
    components = tuple(map(int, release.split(".")))
    if prerelease is None:
        return components, True, ()
    identifiers = []
    for identifier in prerelease.split("."):
        if identifier.isdigit():
            if WREN_NUMBER.fullmatch(identifier) is None:
                return None
            identifiers.append((1, int(identifier)))
        else:
            identifiers.append((0, identifier))
    return components, False, tuple(identifiers)


def heron(value):
    match = HERON.fullmatch(value)
    if match is None:
        return None
    epoch, release, suffix, suffix_number = match.groups()
    components = tuple(map(int, release.split(".")))
    return int(epoch or 0), components + (0,) * (5 - len(components)), SUFFIX_RANK[suffix], int(suffix_number or 0)


def crane_part(value):
    runs = []
    # The final empty pair compares a finished part against a further run.
    for nondigits, digits in CRANE_PARTS.findall(value):
        if len(digits) > 9:
            return None
        letters = tuple(CRANE_CHARACTER_RANK.get(char, ord(char)) for char in nondigits)
        runs.append((letters + (1,), int(digits or 0)))
    return tuple(runs)


def crane(value):
    match = CRANE.fullmatch(value)
    if match is None:
        return None
    epoch, upstream, revision = match.groups()
    upstream_key = crane_part(upstream)
    revision_key = crane_part(revision or "0")
    if upstream_key is None or revision_key is None:
        return None
    return int(epoch or 0), upstream_key, revision_key


PARSERS = {"plain": plain, "wren": wren, "heron": heron, "crane": crane}


@lru_cache(maxsize=16384)
def parse_version(ecosystem, value):
    return PARSERS[ecosystem](value)


def version_key(ecosystem, value):
    if type(value) is str and 1 <= len(value) <= 64 and value.isascii():
        return parse_version(ecosystem, value)
    return None


def package_key(record):
    return record.get("ecosystem", "plain"), record["package"]
