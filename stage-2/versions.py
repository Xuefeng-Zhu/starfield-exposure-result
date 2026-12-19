"""Parse public version text to immutable numeric ordering keys.

The original spelling stays on each record. A release lookup uses only its key.
"""
import re
from functools import lru_cache

ECOSYSTEMS = ("plain", "wren", "heron", "crane")
NUM = r"(?:0|[1-9][0-9]{0,8})"
CORE = rf"{NUM}\.{NUM}\.{NUM}"
WORDS = r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*"
WREN = re.compile(rf"({CORE})(?:-({WORDS}))?(?:\+{WORDS})?")
HERON = re.compile(rf"(?:({NUM})!)?({NUM}(?:\.{NUM}){{0,4}})(?:(a|b|rc|\.dev|\.post)({NUM}))?")
CRANE = re.compile(rf"(?:({NUM}):)?([0-9][A-Za-z0-9.+~]*)(?:-([A-Za-z0-9.+~]+))?")
SUFFIX = (".dev", "a", "b", "rc", None, ".post")


def components(text):
    return tuple(map(int, text.split(".")))


def pre_id(text):
    if not text.isdigit():
        return 0, text
    if not re.fullmatch(NUM, text):
        raise ValueError("invalid pre-release number")
    return 1, int(text)


def crane_part(text):
    # Within a non-digit run, end (1) sorts between tilde and letters.
    # Append an empty pair to make 1~rc sort before 1, and 1a after 1.
    part = []
    ranks = {"~": 0, ".": 128, "+": 129}
    for letters, digits in re.findall(r"([A-Za-z.+~]*)([0-9]*)", text):
        chars = tuple(ranks.get(c, ord(c)) for c in letters) + (1,)
        part.append((chars, int(digits or 0)))
    return tuple(part)


@lru_cache(maxsize=32768)
def key(eco, text):
    if not isinstance(text, str) or len(text) > 64:
        raise ValueError("invalid version text")
    if eco == "plain" and re.fullmatch(CORE, text):
        return components(text)
    if eco == "wren" and (match := WREN.fullmatch(text)):
        base, pre = match.groups()
        return components(base), pre is None, tuple(map(pre_id, pre.split("."))) if pre else ()
    if eco == "heron" and (match := HERON.fullmatch(text)):
        epoch, release, suffix, n = match.groups()
        parts = components(release)
        return int(epoch or 0), parts + (0,) * (5 - len(parts)), SUFFIX.index(suffix), int(n or 0)
    if eco == "crane" and (match := CRANE.fullmatch(text)) and not re.search("[0-9]{10}", text):
        epoch, upstream, revision = match.groups()
        return int(epoch or 0), crane_part(upstream), crane_part(revision or "0")
    raise ValueError("invalid version")
