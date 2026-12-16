"""Version identities and sort keys for the four Exposure ecosystems."""

from functools import lru_cache
import re


ECOSYSTEMS = ("plain", "wren", "heron", "crane")
NUMBER = r"(?:0|[1-9][0-9]{0,8})"
TRIPLE = rf"{NUMBER}\.{NUMBER}\.{NUMBER}"
IDENTIFIERS = r"[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*"
PLAIN = re.compile(TRIPLE)
WREN = re.compile(rf"({TRIPLE})(?:-({IDENTIFIERS}))?(?:\+({IDENTIFIERS}))?")
HERON = re.compile(
    rf"(?:(?P<epoch>{NUMBER})!)?(?P<release>{NUMBER}(?:\.{NUMBER}){{0,4}})"
    rf"(?:(?P<phase>a|b|rc|\.post|\.dev)(?P<serial>{NUMBER}))?"
)
CRANE = re.compile(rf"(?:(?P<epoch>{NUMBER}):)?(?P<upstream>[0-9][0-9A-Za-z.+~]*)(?:-(?P<revision>[0-9A-Za-z.+~]+))?")
CRANE_RUNS = re.compile(r"([^0-9]*)([0-9]*)")
CRANE_LETTERS = {character: index for index, character in enumerate(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz", start=2,
)}
CRANE_CHARACTERS = {"~": 0, **CRANE_LETTERS, ".": 54, "+": 55}
HERON_PHASES = {".dev": 0, "a": 1, "b": 2, "rc": 3, None: 4, ".post": 5}


def plain_key(text):
    if not PLAIN.fullmatch(text):
        raise ValueError("Invalid plain version")
    return tuple(map(int, text.split(".")))


def wren_key(text):
    match = WREN.fullmatch(text)
    if not match:
        raise ValueError("Invalid wren version")
    release, prerelease, _build = match.groups()
    core = tuple(map(int, release.split(".")))
    if prerelease is None:
        return core, 1, ()
    identifiers = []
    for item in prerelease.split("."):
        if item.isdecimal():
            if not re.fullmatch(NUMBER, item):
                raise ValueError("Invalid numeric wren identifier")
            identifiers.append((1, int(item)))
        else:
            identifiers.append((0, item))
    return core, 0, tuple(identifiers)


def heron_key(text):
    match = HERON.fullmatch(text)
    if not match:
        raise ValueError("Invalid heron version")
    epoch, release, phase, serial = match.groups()
    parts = tuple(map(int, release.split(".")))
    return int(epoch or 0), parts + (0,) * (5 - len(parts)), HERON_PHASES[phase], int(serial or 0)


def crane_part(text):
    runs = []
    for characters, digits in CRANE_RUNS.findall(text):
        if not characters and not digits:
            break
        if len(digits) > 9:
            raise ValueError("A crane digit run is too long")
        # The end of a non-digit run sorts after a tilde and before a letter.
        characters_key = tuple(CRANE_CHARACTERS[item] for item in characters) + (1,)
        runs.append((characters_key, int(digits or 0)))
    # At the end, compare against empty runs. A following tilde can sort below
    # an ended part, so the usual tuple prefix rule would give the wrong order.
    return tuple(runs) + (((1,), 0),) * (33 - len(runs))


def crane_key(text):
    match = CRANE.fullmatch(text)
    if not match:
        raise ValueError("Invalid crane version")
    epoch, upstream, revision = match.groups()
    return int(epoch or 0), crane_part(upstream), crane_part(revision or "0")


ORDERS = {"plain": plain_key, "wren": wren_key, "heron": heron_key, "crane": crane_key}


@lru_cache(maxsize=16384)
def version_key(ecosystem, text):
    if ecosystem not in ORDERS or not isinstance(text, str) or not 1 <= len(text) <= 64:
        raise ValueError("Invalid ecosystem version")
    return ORDERS[ecosystem](text)
