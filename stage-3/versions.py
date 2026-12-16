"""Validation and comparable keys. Output records retain the original spelling."""

import re
from functools import lru_cache


ECOSYSTEMS = ("plain", "wren", "heron", "crane")
NUMBER = r"(?:0|[1-9][0-9]{0,8})"
TRIPLE = rf"{NUMBER}\.{NUMBER}\.{NUMBER}"
IDENTIFIERS = r"[0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*"
PLAIN = re.compile(TRIPLE)
WREN = re.compile(rf"({TRIPLE})(?:-({IDENTIFIERS}))?(?:\+{IDENTIFIERS})?")
HERON = re.compile(rf"(?:({NUMBER})!)?({NUMBER}(?:\.{NUMBER}){{0,4}})"
                   rf"(?:(a|b|rc|\.post|\.dev)({NUMBER}))?")
SUFFIX = (".dev", "a", "b", "rc", None, ".post")
CRANE = re.compile(rf"(?:({NUMBER}):)?([0-9][0-9A-Za-z.+~]*)(?:-([0-9A-Za-z.+~]+))?")
CHAR_RANK = {"~": -1, ".": 123, "+": 124}


def crane_part(part):
    # Zero marks the end of a non-digit run, after ~ and before letters.
    # Append the same end marker to the part so 1~ sorts before 1.
    result = []
    for text, digits in re.findall(r"([^0-9]*)([0-9]*)", part):
        if not text and not digits:
            break
        if len(digits) > 9:
            raise ValueError("digit run exceeds nine digits")
        result.extend(CHAR_RANK.get(char, ord(char)) for char in text)
        result.extend((0, int(digits or "0")))
    result.append(0)
    return tuple(result)


def prerelease(identifier):
    if identifier.isdigit():
        if not re.fullmatch(NUMBER, identifier):
            raise ValueError("invalid pre-release number")
        return 1, int(identifier)
    return 0, identifier


def version_key(ecosystem, value):
    if ecosystem not in ECOSYSTEMS or type(value) is not str or not 1 <= len(value) <= 64:
        raise ValueError("invalid ecosystem or version")
    return parse(ecosystem, value)


@lru_cache(32768)
def parse(ecosystem, value):
    if ecosystem == "plain" and PLAIN.fullmatch(value):
        return tuple(map(int, value.split(".")))
    if ecosystem == "wren" and (m := WREN.fullmatch(value)):
        triple, pre = m.groups()
        identifiers = tuple(map(prerelease, pre.split("."))) if pre else ()
        return tuple(map(int, triple.split("."))), pre is None, identifiers
    if ecosystem == "heron" and (m := HERON.fullmatch(value)):
        epoch, release, suffix, index = m.groups()
        components = tuple(map(int, release.split(".")))
        return int(epoch or 0), components + (0,) * (5 - len(components)), SUFFIX.index(suffix), int(index or 0)
    if ecosystem == "crane" and (m := CRANE.fullmatch(value)):
        epoch, upstream, revision = m.groups()
        return int(epoch or 0), crane_part(upstream), crane_part(revision or "0")
    raise ValueError("invalid version")
