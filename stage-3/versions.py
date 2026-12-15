"""Comparable, hashable identities for versions. Display strings stay on records."""
import re
from functools import lru_cache

ECOSYSTEMS = ("plain", "wren", "heron", "crane")
NUMBER = r"(?:0|[1-9][0-9]{0,8})"
TRIPLE = re.compile(rf"{NUMBER}\.{NUMBER}\.{NUMBER}")
LABEL = re.compile(r"[A-Za-z0-9-]+")
HERON = re.compile(rf"({NUMBER}(?:\.{NUMBER}){{0,4}})(?:(a|b|rc|\.dev|\.post)({NUMBER}))?")
SUFFIXES = (".dev", "a", "b", "rc", None, ".post")
CRANE = re.compile(r"[0-9][A-Za-z0-9.+~]*(?:-[A-Za-z0-9.+~]+)?")
RANK = {"~": -1, ".": 128, "+": 129}


def key(row):
    return row.get("ecosystem", "plain"), row["package"]


def number(text):
    if not re.fullmatch(NUMBER, text):
        raise ValueError
    return int(text)


def triple(text):
    if not TRIPLE.fullmatch(text):
        raise ValueError
    return tuple(map(int, text.split(".")))


def labels(text):
    parts = text.split(".")
    if not all(LABEL.fullmatch(part) for part in parts):
        raise ValueError
    return parts


def wren(text):
    body, plus, metadata = text.partition("+")
    if plus:
        labels(metadata)
    core, dash, pre = body.partition("-")
    if not dash:
        return triple(core), True, ()
    ids = tuple((1, number(x)) if x.isdigit() else (0, x) for x in labels(pre))
    return triple(core), False, ids


def heron(text):
    epoch, sep, body = text.rpartition("!")
    parsed = HERON.fullmatch(body)
    if not parsed:
        raise ValueError
    release, suffix, serial = parsed.groups()
    core = tuple(map(int, release.split(".")))
    return (number(epoch) if sep else 0, core + (0,) * (5 - len(core)),
            SUFFIXES.index(suffix), int(serial or 0))


def crane_part(part):
    # Explicit terminators let a tilde sort before the end of either a run
    # or the entire part. Empty numeric runs and written zeros compare equal.
    runs = []
    pos = 0
    while pos < len(part):
        chars = []
        while pos < len(part) and not part[pos].isdigit():
            ch = part[pos]
            chars.append(RANK.get(ch, ord(ch)))
            pos += 1
        chars.append(0)
        start = pos
        while pos < len(part) and part[pos].isdigit():
            pos += 1
        if pos - start > 9:
            raise ValueError
        runs.append((tuple(chars), int(part[start:pos] or 0)))
    runs.append(((0,), 0))
    return tuple(runs)


def crane(text):
    epoch, sep, body = text.rpartition(":")
    if not CRANE.fullmatch(body):
        raise ValueError
    upstream, _, revision = body.partition("-")
    return number(epoch) if sep else 0, crane_part(upstream), crane_part(revision or "0")


@lru_cache(maxsize=32768)
def version(eco, text):
    if not 1 <= len(text) <= 64 or not text.isascii():
        raise ValueError
    return {"plain": triple, "wren": wren, "heron": heron, "crane": crane}[eco](text)
