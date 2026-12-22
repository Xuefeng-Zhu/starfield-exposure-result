"""Ecosystem-specific total orders. Keep source spelling outside these keys."""
import re
from functools import lru_cache

ECOSYSTEMS = ("plain", "wren", "heron", "crane")
NUM = r"(?:0|[1-9][0-9]{0,8})"
TRIPLE = rf"({NUM})\.({NUM})\.({NUM})"
LABELS = r"[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*"
WREN = re.compile(rf"{TRIPLE}(?:-({LABELS}))?(?:\+{LABELS})?")
HERON = re.compile(rf"(?:({NUM})!)?({NUM}(?:\.{NUM}){{0,4}})(?:(a|b|rc|\.post|\.dev)({NUM}))?")
CRANE = re.compile(rf"(?:({NUM}):)?([0-9][0-9A-Za-z.+~]*)(?:-([0-9A-Za-z.+~]+))?")
SUFFIXES = (".dev", "a", "b", "rc", None, ".post")
CHARS = {"~": -1, ".": 127, "+": 128}


def label(text):
    if not text.isdigit():
        return 0, text
    if not re.fullmatch(NUM, text):
        raise ValueError
    return 1, int(text)


def part(text):
    # End markers sort after tilde, before any other character. An empty
    # numeric run compares equal to zero, even at the end of a revision.
    runs = []
    for letters, digits in re.findall(r"([^0-9]*)([0-9]*)", text):
        if len(digits) > 9:
            raise ValueError
        order = tuple(CHARS.get(ch, ord(ch)) for ch in letters) + (0,)
        runs.append((order, int(digits or "0")))
    return tuple(runs)


@lru_cache(32768)
def number(ecosystem, text):
    if not 1 <= len(text) <= 64:
        raise ValueError
    if ecosystem == "plain":
        m = re.fullmatch(TRIPLE, text)
        if m:
            return tuple(map(int, m.groups()))
    elif ecosystem == "wren":
        m = WREN.fullmatch(text)
        if m:
            a, b, c, pre = m.groups()
            ids = tuple(map(label, pre.split("."))) if pre else ()
            return int(a), int(b), int(c), pre is None, ids
    elif ecosystem == "heron":
        m = HERON.fullmatch(text)
        if m:
            epoch, release, suffix, n = m.groups()
            values = tuple(map(int, release.split(".")))
            return int(epoch or 0), values + (0,) * (5 - len(values)), SUFFIXES.index(suffix), int(n or 0)
    elif ecosystem == "crane":
        m = CRANE.fullmatch(text)
        if m:
            epoch, upstream, revision = m.groups()
            return int(epoch or 0), part(upstream), part(revision or "0")
    raise ValueError
