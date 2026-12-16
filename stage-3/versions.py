"""Comparable and hashable version keys, independent of display spelling."""
import re
from functools import lru_cache

ECOSYSTEMS = ("plain", "wren", "heron", "crane")
NUMBER = r"(?:0|[1-9][0-9]{0,8})"
CORE = rf"{NUMBER}\.{NUMBER}\.{NUMBER}"
LABELS = r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*"
WREN = re.compile(rf"({CORE})(?:-({LABELS}))?(?:\+{LABELS})?")
HERON = re.compile(rf"(?:({NUMBER})!)?({NUMBER}(?:\.{NUMBER}){{0,4}})(?:(a|b|rc|\.dev|\.post)({NUMBER}))?")
CRANE = re.compile(rf"(?:({NUMBER}):)?([0-9][A-Za-z0-9.+~]*)(?:-([A-Za-z0-9.+~]+))?")
SUFFIXES = (".dev", "a", "b", "rc", None, ".post")


def key(row):
    return row.get("ecosystem", "plain"), row["package"]


def named(row):
    return dict(row, ecosystem=key(row)[0])


def crane_part(text):
    # Each nonnumeric run ends with a sentinel between '~' and letters.
    # A final sentinel pair lets a trailing '~' compare below a shorter part.
    ranks = {"~": 0, ".": 127, "+": 128}
    runs = []
    for chars, digits in re.findall(r"([^0-9]*)([0-9]*)", text):
        if len(digits) > 9:
            raise ValueError
        nonnumeric = tuple(ranks.get(c, ord(c)) for c in chars) + (1,)
        runs.append((nonnumeric, int(digits or 0)))
    return tuple(runs)


def identifier(text):
    if not text.isdigit():
        return 0, text
    if not re.fullmatch(NUMBER, text):
        raise ValueError
    return 1, int(text)


@lru_cache(32768)
def version(eco, text):
    if len(text) > 64:
        raise ValueError
    if eco == "plain" and re.fullmatch(CORE, text):
        return tuple(map(int, text.split(".")))
    if eco == "wren" and (match := WREN.fullmatch(text)):
        core, pre = match.groups()
        return (version("plain", core), pre is None,
                tuple(map(identifier, pre.split("."))) if pre else ())
    if eco == "heron" and (match := HERON.fullmatch(text)):
        epoch, numbers, suffix, serial = match.groups()
        parts = tuple(map(int, numbers.split(".")))
        return (int(epoch or 0), parts + (0,) * (5 - len(parts)),
                SUFFIXES.index(suffix), int(serial or 0))
    if eco == "crane" and (match := CRANE.fullmatch(text)):
        epoch, upstream, revision = match.groups()
        return int(epoch or 0), crane_part(upstream), crane_part(revision or "0")
    raise ValueError
