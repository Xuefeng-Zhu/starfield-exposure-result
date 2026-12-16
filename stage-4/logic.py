"""Exposure stage-1 domain logic (no HTTP, no storage files).

Check order (spec section 4) is implemented literally in each handler:
token -> permission -> path ids -> body -> idempotency repeat -> stale_time
-> state needed.  Successful (200/201) mutating responses, and refusals
reached after the idempotency stage, are recorded under the caller's
idempotency key and reported to the persistence hook before the HTTP
layer sends the response.
"""
import bisect
import copy
import functools
import hashlib
import heapq
import json
import re
import sys
import time
import traceback

PKG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
VER_RE = re.compile(
    r"^(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})$"
)
EXPORT_FORMAT = "exposure-stage4-v1"
EXPORT_FORMAT_V3 = "exposure-stage3-v1"
EXPORT_FORMAT_V2 = "exposure-stage2-v1"
EXPORT_FORMAT_V1 = "exposure-stage1-v1"
_UNSET = object()


class ApiError(Exception):
    def __init__(self, status, code, message=None):
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message or code


def e422(msg="validation_failed"):
    return ApiError(422, "validation_failed", msg)


def e404(msg="not_found"):
    return ApiError(404, "not_found", msg)


def is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def is_nonempty_str(x):
    return isinstance(x, str) and len(x) > 0


@functools.lru_cache(maxsize=None)
def parse_ver(s):
    parts = s.split(".")
    return (int(parts[0]), int(parts[1]), int(parts[2]))


def valid_version(s):
    return isinstance(s, str) and VER_RE.match(s) is not None


def range_contains(vt, r):
    lo = r["introduced"]
    hi = r["fixed"]
    if lo is not None and vt < parse_ver(lo):
        return False
    if hi is not None and vt >= parse_ver(hi):
        return False
    return True



# ---------------------------------------------------------- ecosystems (S2)
ECOSYSTEMS = ("plain", "wren", "heron", "crane")
_NUM = r"(?:0|[1-9][0-9]{0,8})"
_PLAIN_RE = re.compile(r"^(" + _NUM + r")\.(" + _NUM + r")\.(" + _NUM + r")$")
_WREN_RE = re.compile(
    r"^(" + _NUM + r")\.(" + _NUM + r")\.(" + _NUM + r")"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)
_HERON_RE = re.compile(
    r"^(?:(" + _NUM + r")!)?(" + _NUM + r"(?:\." + _NUM + r"){0,4})"
    r"(?:(a|b|rc)(" + _NUM + r")|\.(post|dev)(" + _NUM + r"))?$"
)
_CRANE_RE = re.compile(
    r"^(?:(" + _NUM + r"):)?([0-9][0-9A-Za-z.+~]*?)"
    r"(?:-([0-9A-Za-z.+~]+))?$"
)


def _crane_nd_key(run):
    out = []
    for ch in run:
        if ch == "~":
            out.append((0,))
        elif ch == ".":
            out.append((3,))
        elif ch == "+":
            out.append((4,))
        else:  # letter
            out.append((2, ch))
    out.append((1,))  # end-of-run terminator: ~ < end < letters < . < +
    return tuple(out)


def _crane_tokens(s):
    tokens = []
    i = 0
    n = len(s)
    while i < n:
        j = i
        while j < n and not ("0" <= s[j] <= "9"):
            j += 1
        tokens.append(_crane_nd_key(s[i:j]))
        i = j
        if i >= n:
            break
        j = i
        while j < n and ("0" <= s[j] <= "9"):
            j += 1
        tokens.append(int(s[i:j]))
        i = j
    if tokens and isinstance(tokens[-1], int):
        tokens.append(_crane_nd_key(""))
    if not tokens:
        tokens.append(_crane_nd_key(""))
    return tuple(tokens)


def _crane_normalized(tokens):
    toks = list(tokens)
    while len(toks) >= 3 and toks[-1] == _crane_nd_key("") and toks[-2] == 0:
        toks.pop()
        toks.pop()
    return tuple(toks)


class _CranePartKey(tuple):
    """Comparable crane upstream/revision key.  Comparison follows the
    spec run-by-run with implicit empty/zero runs past the end (so a
    trailing '~' run is older than end-of-string); equality is by that
    same comparison, hashing by the zero-padded normal form."""

    def _cmp(self, other):
        n = max(len(self), len(other))
        for i in range(n):
            if i % 2 == 0:
                a = self[i] if i < len(self) else _crane_nd_key("")
                b = other[i] if i < len(other) else _crane_nd_key("")
            else:
                a = self[i] if i < len(self) else 0
                b = other[i] if i < len(other) else 0
            if a < b:
                return -1
            if a > b:
                return 1
        return 0

    def __lt__(self, other):
        if isinstance(other, tuple):
            return self._cmp(other) < 0
        return NotImplemented

    def __le__(self, other):
        if isinstance(other, tuple):
            return self._cmp(other) <= 0
        return NotImplemented

    def __gt__(self, other):
        if isinstance(other, tuple):
            return self._cmp(other) > 0
        return NotImplemented

    def __ge__(self, other):
        if isinstance(other, tuple):
            return self._cmp(other) >= 0
        return NotImplemented

    def __eq__(self, other):
        if isinstance(other, tuple):
            return self._cmp(other) == 0
        return NotImplemented

    def __ne__(self, other):
        eq = self.__eq__(other)
        if eq is NotImplemented:
            return eq
        return not eq

    def __hash__(self):
        return hash(_crane_normalized(tuple(self)))


def _crane_part_key(s):
    return _CranePartKey(_crane_tokens(s))


@functools.lru_cache(maxsize=None)
def ver_key(eco, text):
    """Comparable canonical key for a version of `eco`; raises ValueError
    if text is not a version of that ecosystem (or >64 chars).  Two texts
    are the same version iff their keys are equal."""
    if not isinstance(text, str) or len(text) == 0 or len(text) > 64:
        raise ValueError("bad version")
    if eco == "plain":
        m = _PLAIN_RE.match(text)
        if m is None:
            raise ValueError("bad plain version")
        return (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    if eco == "wren":
        m = _WREN_RE.match(text)
        if m is None:
            raise ValueError("bad wren version")
        pre = m.group(4)
        if pre is None:
            pre_key = (1,)
        else:
            id_keys = []
            for ident in pre.split("."):
                if ident.isdigit():
                    if re.match(r"^(0|[1-9][0-9]{0,8})$", ident) is None:
                        raise ValueError("bad wren numeric identifier")
                    id_keys.append((1, int(ident)))
                else:
                    id_keys.append((0, ident))
            pre_key = (0, tuple(id_keys))
        return (int(m.group(1)), int(m.group(2)), int(m.group(3)), pre_key)
    if eco == "heron":
        m = _HERON_RE.match(text)
        if m is None:
            raise ValueError("bad heron version")
        epoch = int(m.group(1)) if m.group(1) is not None else 0
        release = tuple(int(x) for x in m.group(2).split("."))
        release = release + (0,) * (5 - len(release))
        if m.group(3) is not None:
            rank = {"a": 1, "b": 2, "rc": 3}[m.group(3)]
            num = int(m.group(4))
        elif m.group(5) is not None:
            rank = {"dev": 0, "post": 5}[m.group(5)]
            num = int(m.group(6))
        else:
            rank, num = 4, 0
        return (epoch, release, rank, num)
    if eco == "crane":
        m = _CRANE_RE.match(text)
        if m is None:
            raise ValueError("bad crane version")
        upstream = m.group(2)
        revision = m.group(3)
        for part in (upstream, revision):
            if part is None:
                continue
            for run in re.findall(r"[0-9]+", part):
                if len(run) > 9:
                    raise ValueError("crane digit run too long")
        epoch = int(m.group(1)) if m.group(1) is not None else 0
        rev_key = _crane_part_key(revision) if revision is not None else _crane_part_key("0")
        return (epoch, _crane_part_key(upstream), rev_key)
    raise ValueError("unknown ecosystem")


def valid_version_eco(eco, text):
    try:
        ver_key(eco, text)
        return True
    except Exception:
        return False


def range_contains_eco(eco, key, r):
    lo = r["introduced"]
    hi = r["fixed"]
    if lo is not None and key < ver_key(eco, lo):
        return False
    if hi is not None and key >= ver_key(eco, hi):
        return False
    return True


def v_ecosystem(body):
    eco = body.get("ecosystem", "plain")
    if eco not in ECOSYSTEMS:
        raise e422()
    return eco


def v_version_eco(eco, x):
    if not valid_version_eco(eco, x):
        raise e422()
    return x


def v_ranges_eco(x, eco):
    if not isinstance(x, list) or not (1 <= len(x) <= 10):
        raise e422()
    out = []
    for r in x:
        if not isinstance(r, dict) or set(r.keys()) != {"introduced", "fixed"}:
            raise e422()
        lo, hi = r["introduced"], r["fixed"]
        if lo is not None and not valid_version_eco(eco, lo):
            raise e422()
        if hi is not None and not valid_version_eco(eco, hi):
            raise e422()
        if lo is not None and hi is not None and not (ver_key(eco, lo) < ver_key(eco, hi)):
            raise e422()
        out.append({"introduced": lo, "fixed": hi})
    return out


def pkey(eco, pkg):
    return eco + ":" + pkg


def split_pkey(k):
    eco, pkg = k.split(":", 1)
    return eco, pkg


def cid_of(eco, text):
    if eco == "crane":
        m = _CRANE_RE.match(text)
        if m is None:
            raise ValueError("bad crane version")
        epoch = int(m.group(1)) if m.group(1) is not None else 0
        upstream = m.group(2)
        revision = m.group(3)
        rev = revision if revision is not None else "0"
        return repr((epoch, _crane_normalized(_crane_tokens(upstream)),
                     _crane_normalized(_crane_tokens(rev))))
    return repr(ver_key(eco, text))


def fix_by_delta(severity):
    if severity >= 90:
        return 7
    if severity >= 70:
        return 30
    if severity >= 40:
        return 90
    return 180


def canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def empty_state():
    return {
        "max_day": 0,
        "teams": {},
        "deployments": {},
        "special_tokens": {"feed": None, "scanner": None, "ops": None},
        "ever_tokens": {},
        "releases": {},
        "advisories": {},
        "exposures": {},
        "plans": {},
        "idempotency": {},
        "freezes": {},
        "asof_floor": 0,
        "exposure_history": {},
        "acceptances": [],
        "day_seq_log": [],
        "seq_counter": 0,
        "known_floor": 0,
        "scan_floor": 0,
    }


# ---------------------------------------------------------------- validators
def require_fields(body, required, optional=()):
    if not isinstance(body, dict):
        raise e422()
    keys = set(body.keys())
    if not required.issubset(keys) or not keys.issubset(set(required) | set(optional)):
        raise e422()


def v_day(body):
    d = body.get("day")
    if not is_int(d) or d < 0:
        raise e422()
    return d


def v_package(x):
    if not isinstance(x, str) or PKG_RE.match(x) is None:
        raise e422()
    return x


def v_id(x):
    if not isinstance(x, str) or ID_RE.match(x) is None:
        raise e422()
    return x


def v_version(x):
    if not valid_version(x):
        raise e422()
    return x


def v_criticality(x):
    if not is_int(x) or not (1 <= x <= 5):
        raise e422()
    return x


def v_windows(x):
    if not isinstance(x, list) or len(x) == 0:
        raise e422()
    if any(not is_int(w) or not (0 <= w <= 6) for w in x):
        raise e422()
    if len(set(x)) != len(x):
        raise e422()
    return list(x)


def v_ranges(x):
    if not isinstance(x, list) or not (1 <= len(x) <= 10):
        raise e422()
    out = []
    for r in x:
        if not isinstance(r, dict) or set(r.keys()) != {"introduced", "fixed"}:
            raise e422()
        lo, hi = r["introduced"], r["fixed"]
        if lo is not None and not valid_version(lo):
            raise e422()
        if hi is not None and not valid_version(hi):
            raise e422()
        if lo is not None and hi is not None and not (parse_ver(lo) < parse_ver(hi)):
            raise e422()
        out.append({"introduced": lo, "fixed": hi})
    return out


def validate_state(state):
    """Deep-validate an imported internal state. Returns True/False."""
    try:
        validate_state_or_raise(state)
        return True
    except Exception:
        return False


def validate_state_v1_or_raise(st):
    if not isinstance(st, dict):
        raise e422()
    expected = {
        "max_day", "teams", "deployments", "special_tokens", "ever_tokens",
        "releases", "advisories", "exposures", "plans", "idempotency",
    }
    if set(st.keys()) != expected:
        raise e422()
    if not is_int(st["max_day"]) or st["max_day"] < 0:
        raise e422()
    teams = st["teams"]
    if not isinstance(teams, dict):
        raise e422()
    current_tokens = []
    for tid, t in teams.items():
        v_id(tid)
        if not isinstance(t, dict) or set(t.keys()) != {"team_id", "token"}:
            raise e422()
        if t["team_id"] != tid or not is_nonempty_str(t["token"]):
            raise e422()
        current_tokens.append(t["token"])
    sp = st["special_tokens"]
    if not isinstance(sp, dict) or set(sp.keys()) != {"feed", "scanner", "ops"}:
        raise e422()
    for role in ("feed", "scanner", "ops"):
        v = sp[role]
        if v is None:
            if teams:
                # special tokens are always set once a reset happened; an
                # all-empty state (no teams) may have None.
                if any(True for _ in current_tokens):
                    raise e422()
            continue
        if not is_nonempty_str(v):
            raise e422()
        current_tokens.append(v)
    if len(current_tokens) != len(set(current_tokens)):
        raise e422()
    ever = st["ever_tokens"]
    if not isinstance(ever, dict):
        raise e422()
    for tok, val in ever.items():
        if not is_nonempty_str(tok) or val != 1 or isinstance(val, bool):
            raise e422()
    for tok in current_tokens:
        if tok not in ever:
            raise e422()
    releases = st["releases"]
    if not isinstance(releases, dict):
        raise e422()
    for pkg, vers in releases.items():
        v_package(pkg)
        if not isinstance(vers, dict):
            raise e422()
        for ver, d in vers.items():
            v_version(ver)
            if not is_int(d) or d < 0:
                raise e422()
    advisories = st["advisories"]
    if not isinstance(advisories, dict):
        raise e422()
    for aid, a in advisories.items():
        v_id(aid)
        if not isinstance(a, dict) or set(a.keys()) != {
            "advisory_id", "package", "ranges", "severity", "likelihood",
            "published_day", "exploited_day",
        }:
            raise e422()
        if a["advisory_id"] != aid:
            raise e422()
        v_package(a["package"])
        v_ranges(a["ranges"])
        if not is_int(a["severity"]) or not (0 <= a["severity"] <= 100):
            raise e422()
        if not is_int(a["likelihood"]) or not (0 <= a["likelihood"] <= 1000):
            raise e422()
        if not is_int(a["published_day"]) or a["published_day"] < 0:
            raise e422()
        ed = a["exploited_day"]
        if ed is not None and (not is_int(ed) or ed < a["published_day"]):
            raise e422()
    deps = st["deployments"]
    if not isinstance(deps, dict):
        raise e422()
    for did, d in deps.items():
        v_id(did)
        if not isinstance(d, dict) or set(d.keys()) != {
            "deployment_id", "team_id", "criticality", "windows", "packages",
            "last_scan_day", "changes",
        }:
            raise e422()
        if d["deployment_id"] != did or d["team_id"] not in teams:
            raise e422()
        v_criticality(d["criticality"])
        v_windows(d["windows"])
        if not isinstance(d["packages"], dict):
            raise e422()
        for pkg, ver in d["packages"].items():
            v_package(pkg)
            v_version(ver)
            if pkg not in releases or ver not in releases[pkg]:
                raise e422()
        lsd = d["last_scan_day"]
        if lsd is not None and (not is_int(lsd) or lsd < 0):
            raise e422()
        if not isinstance(d["changes"], list):
            raise e422()
        last_day = -1
        for ch in d["changes"]:
            if not isinstance(ch, dict) or set(ch.keys()) != {"day", "criticality", "windows"}:
                raise e422()
            if not is_int(ch["day"]) or ch["day"] < last_day:
                raise e422()
            last_day = ch["day"]
            if ch["criticality"] is None and ch["windows"] is None:
                raise e422()
            if ch["criticality"] is not None:
                v_criticality(ch["criticality"])
            if ch["windows"] is not None:
                v_windows(ch["windows"])
    exposures = st["exposures"]
    if not isinstance(exposures, dict):
        raise e422()
    for did, by_adv in exposures.items():
        if did not in deps or not isinstance(by_adv, dict):
            raise e422()
        for aid, e in by_adv.items():
            if aid not in advisories or not isinstance(e, dict):
                raise e422()
            if set(e.keys()) != {
                "deployment_id", "advisory_id", "package", "version",
                "opened_day", "fix_by",
            }:
                raise e422()
            adv = advisories[aid]
            dep = deps[did]
            if (
                e["deployment_id"] != did or e["advisory_id"] != aid
                or e["package"] != adv["package"]
                or dep["packages"].get(adv["package"]) != e["version"]
            ):
                raise e422()
            v_version(e["version"])
            if not any(range_contains(parse_ver(e["version"]), r) for r in adv["ranges"]):
                raise e422()
            if not is_int(e["opened_day"]) or e["opened_day"] < 0:
                raise e422()
            if e["fix_by"] != e["opened_day"] + fix_by_delta(adv["severity"]):
                raise e422()
    plans = st["plans"]
    if not isinstance(plans, dict):
        raise e422()
    for day_key, p in plans.items():
        if not isinstance(p, dict) or set(p.keys()) != {"day", "slots", "upgrades"}:
            raise e422()
        if not is_int(p["day"]) or p["day"] < 0 or str(p["day"]) != day_key:
            raise e422()
        if not is_int(p["slots"]) or not (0 <= p["slots"] <= 1000):
            raise e422()
        if not isinstance(p["upgrades"], list) or len(p["upgrades"]) > p["slots"]:
            raise e422()
        seen = set()
        for u in p["upgrades"]:
            if not isinstance(u, dict) or set(u.keys()) != {"deployment_id", "package", "version"}:
                raise e422()
            if u["deployment_id"] not in deps:
                raise e422()
            v_package(u["package"])
            v_version(u["version"])
            if (u["deployment_id"], u["package"]) in seen:
                raise e422()
            seen.add((u["deployment_id"], u["package"]))
    idem = st["idempotency"]
    if not isinstance(idem, dict):
        raise e422()
    for caller_key, by_key in idem.items():
        if not isinstance(caller_key, str) or not isinstance(by_key, dict):
            raise e422()
        for k, rec in by_key.items():
            if not isinstance(k, str) or not (1 <= len(k) <= 200):
                raise e422()
            if not isinstance(rec, dict) or set(rec.keys()) != {
                "path", "fingerprint", "status", "response",
            }:
                raise e422()
            if not isinstance(rec["path"], str) or not rec["path"].startswith("/"):
                raise e422()
            if not isinstance(rec["fingerprint"], str):
                raise e422()
            if not is_int(rec["status"]) or not (100 <= rec["status"] <= 599):
                raise e422()
            if not isinstance(rec["response"], dict):
                raise e422()


def validate_state_v2_or_raise(st):
    """Deep-validate a stage-2 internal state."""
    if not isinstance(st, dict):
        raise e422()
    expected = {
        "max_day", "teams", "deployments", "special_tokens", "ever_tokens",
        "releases", "advisories", "exposures", "plans", "idempotency", "freezes",
    }
    if set(st.keys()) != expected:
        raise e422()
    if not is_int(st["max_day"]) or st["max_day"] < 0:
        raise e422()
    teams = st["teams"]
    if not isinstance(teams, dict):
        raise e422()
    current_tokens = []
    for tid, t in teams.items():
        v_id(tid)
        if not isinstance(t, dict) or set(t.keys()) != {"team_id", "token"}:
            raise e422()
        if t["team_id"] != tid or not is_nonempty_str(t["token"]):
            raise e422()
        current_tokens.append(t["token"])
    sp = st["special_tokens"]
    if not isinstance(sp, dict) or set(sp.keys()) != {"feed", "scanner", "ops"}:
        raise e422()
    for role in ("feed", "scanner", "ops"):
        v = sp[role]
        if v is None:
            if teams:
                raise e422()
            continue
        if not is_nonempty_str(v):
            raise e422()
        current_tokens.append(v)
    if len(current_tokens) != len(set(current_tokens)):
        raise e422()
    ever = st["ever_tokens"]
    if not isinstance(ever, dict):
        raise e422()
    for tok, val in ever.items():
        if not is_nonempty_str(tok) or val != 1 or isinstance(val, bool):
            raise e422()
    for tok in current_tokens:
        if tok not in ever:
            raise e422()
    releases = st["releases"]
    if not isinstance(releases, dict):
        raise e422()
    for comp, vers in releases.items():
        eco, pkg = split_pkey(comp)
        if eco not in ECOSYSTEMS:
            raise e422()
        v_package(pkg)
        if not isinstance(vers, dict):
            raise e422()
        for cid, rel in vers.items():
            if not isinstance(rel, dict) or set(rel.keys()) != {"text", "day", "yanked_day"}:
                raise e422()
            v_version_eco(eco, rel["text"])
            if cid != cid_of(eco, rel["text"]):
                raise e422()
            if not is_int(rel["day"]) or rel["day"] < 0:
                raise e422()
            yd = rel["yanked_day"]
            if yd is not None and (not is_int(yd) or yd < rel["day"]):
                raise e422()
    advisories = st["advisories"]
    if not isinstance(advisories, dict):
        raise e422()
    for aid, a in advisories.items():
        v_id(aid)
        if not isinstance(a, dict) or set(a.keys()) != {
            "advisory_id", "ecosystem", "package", "ranges", "severity",
            "likelihood", "published_day", "exploited_day",
        }:
            raise e422()
        if a["advisory_id"] != aid or a["ecosystem"] not in ECOSYSTEMS:
            raise e422()
        v_package(a["package"])
        v_ranges_eco(a["ranges"], a["ecosystem"])
        if not is_int(a["severity"]) or not (0 <= a["severity"] <= 100):
            raise e422()
        if not is_int(a["likelihood"]) or not (0 <= a["likelihood"] <= 1000):
            raise e422()
        if not is_int(a["published_day"]) or a["published_day"] < 0:
            raise e422()
        ed = a["exploited_day"]
        if ed is not None and (not is_int(ed) or ed < a["published_day"]):
            raise e422()
    deps = st["deployments"]
    if not isinstance(deps, dict):
        raise e422()
    for did, d in deps.items():
        v_id(did)
        if not isinstance(d, dict) or set(d.keys()) != {
            "deployment_id", "team_id", "criticality", "windows", "packages",
            "last_scan_day", "changes",
        }:
            raise e422()
        if d["deployment_id"] != did or d["team_id"] not in teams:
            raise e422()
        v_criticality(d["criticality"])
        v_windows(d["windows"])
        if not isinstance(d["packages"], dict):
            raise e422()
        for comp, ver in d["packages"].items():
            eco, pkg = split_pkey(comp)
            if eco not in ECOSYSTEMS:
                raise e422()
            v_package(pkg)
            v_version_eco(eco, ver)
            if cid_of(eco, ver) not in releases.get(comp, {}):
                raise e422()
        lsd = d["last_scan_day"]
        if lsd is not None and (not is_int(lsd) or lsd < 0):
            raise e422()
        if not isinstance(d["changes"], list):
            raise e422()
        last_day = -1
        for ch in d["changes"]:
            if not isinstance(ch, dict) or set(ch.keys()) != {"day", "criticality", "windows"}:
                raise e422()
            if not is_int(ch["day"]) or ch["day"] < last_day:
                raise e422()
            last_day = ch["day"]
            if ch["criticality"] is None and ch["windows"] is None:
                raise e422()
            if ch["criticality"] is not None:
                v_criticality(ch["criticality"])
            if ch["windows"] is not None:
                v_windows(ch["windows"])
    exposures = st["exposures"]
    if not isinstance(exposures, dict):
        raise e422()
    for did, by_adv in exposures.items():
        if did not in deps or not isinstance(by_adv, dict):
            raise e422()
        for aid, e in by_adv.items():
            if aid not in advisories or not isinstance(e, dict):
                raise e422()
            if set(e.keys()) != {
                "deployment_id", "advisory_id", "ecosystem", "package",
                "version", "opened_day", "fix_by",
            }:
                raise e422()
            adv = advisories[aid]
            dep = deps[did]
            comp = pkey(adv["ecosystem"], adv["package"])
            if (
                e["deployment_id"] != did or e["advisory_id"] != aid
                or e["ecosystem"] != adv["ecosystem"] or e["package"] != adv["package"]
                or dep["packages"].get(comp) != e["version"]
            ):
                raise e422()
            v_version_eco(adv["ecosystem"], e["version"])
            if not any(range_contains_eco(adv["ecosystem"],
                                           ver_key(adv["ecosystem"], e["version"]), r)
                       for r in adv["ranges"]):
                raise e422()
            if not is_int(e["opened_day"]) or e["opened_day"] < 0:
                raise e422()
            if e["fix_by"] != e["opened_day"] + fix_by_delta(adv["severity"]):
                raise e422()
    plans = st["plans"]
    if not isinstance(plans, dict):
        raise e422()
    for day_key, p in plans.items():
        if not isinstance(p, dict) or set(p.keys()) != {"day", "slots", "upgrades"}:
            raise e422()
        if not is_int(p["day"]) or p["day"] < 0 or str(p["day"]) != day_key:
            raise e422()
        if not is_int(p["slots"]) or not (0 <= p["slots"] <= 1000):
            raise e422()
        if not isinstance(p["upgrades"], list):
            raise e422()
        seen = set()
        for u in p["upgrades"]:
            if not isinstance(u, dict) or set(u.keys()) != {
                "deployment_id", "ecosystem", "package", "version",
            }:
                raise e422()
            if u["deployment_id"] not in deps or u["ecosystem"] not in ECOSYSTEMS:
                raise e422()
            v_package(u["package"])
            v_version_eco(u["ecosystem"], u["version"])
            comp = pkey(u["ecosystem"], u["package"])
            if cid_of(u["ecosystem"], u["version"]) not in releases.get(comp, {}):
                raise e422()
            if (u["deployment_id"], comp) in seen:
                raise e422()
            seen.add((u["deployment_id"], comp))
    freezes = st["freezes"]
    if not isinstance(freezes, dict):
        raise e422()
    for did, lst in freezes.items():
        if did not in deps or not isinstance(lst, list):
            raise e422()
        for f in lst:
            if not isinstance(f, dict) or set(f.keys()) != {"from", "until", "day"}:
                raise e422()
            if not is_int(f["from"]) or not is_int(f["until"]) or not is_int(f["day"]):
                raise e422()
            if f["from"] < f["day"] or f["until"] < f["from"] or f["day"] < 0:
                raise e422()
    idem = st["idempotency"]
    if not isinstance(idem, dict):
        raise e422()
    for caller_key, by_key in idem.items():
        if not isinstance(caller_key, str) or not isinstance(by_key, dict):
            raise e422()
        for k, rec in by_key.items():
            if not isinstance(k, str) or not (1 <= len(k) <= 200):
                raise e422()
            if not isinstance(rec, dict) or set(rec.keys()) != {
                "path", "fingerprint", "status", "response",
            }:
                raise e422()
            if not isinstance(rec["path"], str) or not rec["path"].startswith("/"):
                raise e422()
            if not isinstance(rec["fingerprint"], str):
                raise e422()
            if not is_int(rec["status"]) or not (100 <= rec["status"] <= 599):
                raise e422()
            if not isinstance(rec["response"], dict):
                raise e422()


def validate_state_v3_or_raise(st):
    """Deep-validate a stage-2 internal state."""
    if not isinstance(st, dict):
        raise e422()
    expected = {
        "max_day", "teams", "deployments", "special_tokens", "ever_tokens",
        "releases", "advisories", "exposures", "plans", "idempotency", "freezes",
        "asof_floor", "exposure_history",
    }
    if set(st.keys()) != expected:
        raise e422()
    if not is_int(st["max_day"]) or st["max_day"] < 0:
        raise e422()
    if not is_int(st.get("asof_floor")) or st["asof_floor"] < 0 or st["asof_floor"] > st["max_day"]:
        raise e422()
    teams = st["teams"]
    if not isinstance(teams, dict):
        raise e422()
    current_tokens = []
    for tid, t in teams.items():
        v_id(tid)
        if not isinstance(t, dict) or set(t.keys()) != {"team_id", "token"}:
            raise e422()
        if t["team_id"] != tid or not is_nonempty_str(t["token"]):
            raise e422()
        current_tokens.append(t["token"])
    sp = st["special_tokens"]
    if not isinstance(sp, dict) or set(sp.keys()) != {"feed", "scanner", "ops"}:
        raise e422()
    for role in ("feed", "scanner", "ops"):
        v = sp[role]
        if v is None:
            if teams:
                raise e422()
            continue
        if not is_nonempty_str(v):
            raise e422()
        current_tokens.append(v)
    if len(current_tokens) != len(set(current_tokens)):
        raise e422()
    ever = st["ever_tokens"]
    if not isinstance(ever, dict):
        raise e422()
    for tok, val in ever.items():
        if not is_nonempty_str(tok) or val != 1 or isinstance(val, bool):
            raise e422()
    for tok in current_tokens:
        if tok not in ever:
            raise e422()
    releases = st["releases"]
    if not isinstance(releases, dict):
        raise e422()
    for comp, vers in releases.items():
        eco, pkg = split_pkey(comp)
        if eco not in ECOSYSTEMS:
            raise e422()
        v_package(pkg)
        if not isinstance(vers, dict):
            raise e422()
        for cid, rel in vers.items():
            if not isinstance(rel, dict) or set(rel.keys()) != {"text", "day", "yanked_day", "requires"}:
                raise e422()
            reqs = rel["requires"]
            if not isinstance(reqs, list) or len(reqs) > 10:
                raise e422()
            seen_req = set()
            for rq in reqs:
                if not isinstance(rq, dict) or set(rq.keys()) != {"package", "range"}:
                    raise e422()
                v_package(rq["package"])
                if rq["package"] == pkg or rq["package"] in seen_req:
                    raise e422()
                seen_req.add(rq["package"])
                v_ranges_eco([rq["range"]], eco)
            v_version_eco(eco, rel["text"])
            if cid != cid_of(eco, rel["text"]):
                raise e422()
            if not is_int(rel["day"]) or rel["day"] < 0:
                raise e422()
            yd = rel["yanked_day"]
            if yd is not None and (not is_int(yd) or yd < rel["day"]):
                raise e422()
    advisories = st["advisories"]
    if not isinstance(advisories, dict):
        raise e422()
    for aid, a in advisories.items():
        v_id(aid)
        if not isinstance(a, dict) or set(a.keys()) != {
            "advisory_id", "ecosystem", "package", "ranges", "severity",
            "likelihood", "published_day", "exploited_day",
        }:
            raise e422()
        if a["advisory_id"] != aid or a["ecosystem"] not in ECOSYSTEMS:
            raise e422()
        v_package(a["package"])
        v_ranges_eco(a["ranges"], a["ecosystem"])
        if not is_int(a["severity"]) or not (0 <= a["severity"] <= 100):
            raise e422()
        if not is_int(a["likelihood"]) or not (0 <= a["likelihood"] <= 1000):
            raise e422()
        if not is_int(a["published_day"]) or a["published_day"] < 0:
            raise e422()
        ed = a["exploited_day"]
        if ed is not None and (not is_int(ed) or ed < a["published_day"]):
            raise e422()
    deps = st["deployments"]
    if not isinstance(deps, dict):
        raise e422()
    for did, d in deps.items():
        v_id(did)
        if not isinstance(d, dict) or set(d.keys()) != {
            "deployment_id", "team_id", "criticality", "windows", "packages",
            "last_scan_day", "changes", "scan_history", "base_criticality",
            "base_windows",
        }:
            raise e422()
        if d["deployment_id"] != did or d["team_id"] not in teams:
            raise e422()
        v_criticality(d["criticality"])
        v_windows(d["windows"])
        v_criticality(d["base_criticality"])
        v_windows(d["base_windows"])
        if not isinstance(d["scan_history"], list):
            raise e422()
        last_scan_day_seen = -1
        for sh in d["scan_history"]:
            if not isinstance(sh, dict) or set(sh.keys()) != {"day", "packages"}:
                raise e422()
            if not is_int(sh["day"]) or sh["day"] < last_scan_day_seen or sh["day"] < 0:
                raise e422()
            last_scan_day_seen = sh["day"]
            if not isinstance(sh["packages"], dict):
                raise e422()
            for comp2, ver2 in sh["packages"].items():
                eco2, pkg2 = split_pkey(comp2)
                if eco2 not in ECOSYSTEMS:
                    raise e422()
                v_package(pkg2)
                v_version_eco(eco2, ver2)
                if cid_of(eco2, ver2) not in releases.get(comp2, {}):
                    raise e422()
        if not isinstance(d["packages"], dict):
            raise e422()
        for comp, ver in d["packages"].items():
            eco, pkg = split_pkey(comp)
            if eco not in ECOSYSTEMS:
                raise e422()
            v_package(pkg)
            v_version_eco(eco, ver)
            if cid_of(eco, ver) not in releases.get(comp, {}):
                raise e422()
        lsd = d["last_scan_day"]
        if lsd is not None and (not is_int(lsd) or lsd < 0):
            raise e422()
        if not isinstance(d["changes"], list):
            raise e422()
        last_day = -1
        for ch in d["changes"]:
            if not isinstance(ch, dict) or set(ch.keys()) != {"day", "criticality", "windows"}:
                raise e422()
            if not is_int(ch["day"]) or ch["day"] < last_day:
                raise e422()
            last_day = ch["day"]
            if ch["criticality"] is None and ch["windows"] is None:
                raise e422()
            if ch["criticality"] is not None:
                v_criticality(ch["criticality"])
            if ch["windows"] is not None:
                v_windows(ch["windows"])
    exposures = st["exposures"]
    if not isinstance(exposures, dict):
        raise e422()
    for did, by_adv in exposures.items():
        if did not in deps or not isinstance(by_adv, dict):
            raise e422()
        for aid, e in by_adv.items():
            if aid not in advisories or not isinstance(e, dict):
                raise e422()
            if set(e.keys()) != {
                "deployment_id", "advisory_id", "ecosystem", "package",
                "version", "opened_day", "fix_by",
            }:
                raise e422()
            adv = advisories[aid]
            dep = deps[did]
            comp = pkey(adv["ecosystem"], adv["package"])
            if (
                e["deployment_id"] != did or e["advisory_id"] != aid
                or e["ecosystem"] != adv["ecosystem"] or e["package"] != adv["package"]
                or dep["packages"].get(comp) != e["version"]
            ):
                raise e422()
            v_version_eco(adv["ecosystem"], e["version"])
            if not any(range_contains_eco(adv["ecosystem"],
                                           ver_key(adv["ecosystem"], e["version"]), r)
                       for r in adv["ranges"]):
                raise e422()
            if not is_int(e["opened_day"]) or e["opened_day"] < 0:
                raise e422()
            if e["fix_by"] != e["opened_day"] + fix_by_delta(adv["severity"]):
                raise e422()
    plans = st["plans"]
    if not isinstance(plans, dict):
        raise e422()
    for day_key, p in plans.items():
        if not isinstance(p, dict) or set(p.keys()) != {"day", "slots", "upgrades"}:
            raise e422()
        if not is_int(p["day"]) or p["day"] < 0 or str(p["day"]) != day_key:
            raise e422()
        if not is_int(p["slots"]) or not (0 <= p["slots"] <= 1000):
            raise e422()
        if not isinstance(p["upgrades"], list):
            raise e422()
        seen = set()
        for u in p["upgrades"]:
            if not isinstance(u, dict) or set(u.keys()) != {
                "deployment_id", "ecosystem", "package", "version",
            }:
                raise e422()
            if u["deployment_id"] not in deps or u["ecosystem"] not in ECOSYSTEMS:
                raise e422()
            v_package(u["package"])
            v_version_eco(u["ecosystem"], u["version"])
            comp = pkey(u["ecosystem"], u["package"])
            if cid_of(u["ecosystem"], u["version"]) not in releases.get(comp, {}):
                raise e422()
            if (u["deployment_id"], comp) in seen:
                raise e422()
            seen.add((u["deployment_id"], comp))
    freezes = st["freezes"]
    if not isinstance(freezes, dict):
        raise e422()
    for did, lst in freezes.items():
        if did not in deps or not isinstance(lst, list):
            raise e422()
        for f in lst:
            if not isinstance(f, dict) or set(f.keys()) != {"from", "until", "day"}:
                raise e422()
            if not is_int(f["from"]) or not is_int(f["until"]) or not is_int(f["day"]):
                raise e422()
            if f["from"] < f["day"] or f["until"] < f["from"] or f["day"] < 0:
                raise e422()
    hist = st["exposure_history"]
    if not isinstance(hist, dict):
        raise e422()
    for did, by_adv in hist.items():
        if did not in deps or not isinstance(by_adv, dict):
            raise e422()
        for aid, ivs in by_adv.items():
            if aid not in advisories or not isinstance(ivs, list):
                raise e422()
            prev_closed = 0
            prev_open = None
            for iv in ivs:
                if not isinstance(iv, dict) or set(iv.keys()) != {"opened_day", "fix_by", "closed_day"}:
                    raise e422()
                if not is_int(iv["opened_day"]) or iv["opened_day"] < 0:
                    raise e422()
                if iv["fix_by"] != iv["opened_day"] + fix_by_delta(advisories[aid]["severity"]):
                    raise e422()
                if prev_open is not None and iv["opened_day"] < prev_closed:
                    raise e422()
                cd = iv["closed_day"]
                if cd is not None and (not is_int(cd) or cd < iv["opened_day"]):
                    raise e422()
                prev_closed = cd if cd is not None else 10**18
                prev_open = iv["opened_day"]
    idem = st["idempotency"]
    if not isinstance(idem, dict):
        raise e422()
    for caller_key, by_key in idem.items():
        if not isinstance(caller_key, str) or not isinstance(by_key, dict):
            raise e422()
        for k, rec in by_key.items():
            if not isinstance(k, str) or not (1 <= len(k) <= 200):
                raise e422()
            if not isinstance(rec, dict) or set(rec.keys()) != {
                "path", "fingerprint", "status", "response",
            }:
                raise e422()
            if not isinstance(rec["path"], str) or not rec["path"].startswith("/"):
                raise e422()
            if not isinstance(rec["fingerprint"], str):
                raise e422()
            if not is_int(rec["status"]) or not (100 <= rec["status"] <= 599):
                raise e422()
            if not isinstance(rec["response"], dict):
                raise e422()


def validate_state_or_raise(st):
    """Deep-validate a stage-2 internal state."""
    if not isinstance(st, dict):
        raise e422()
    expected = {
        "max_day", "teams", "deployments", "special_tokens", "ever_tokens",
        "releases", "advisories", "exposures", "plans", "idempotency", "freezes",
        "asof_floor", "exposure_history", "acceptances", "day_seq_log",
        "seq_counter", "known_floor", "scan_floor",
    }
    if set(st.keys()) != expected:
        raise e422()
    if not is_int(st["max_day"]) or st["max_day"] < 0:
        raise e422()
    if not is_int(st.get("asof_floor")) or st["asof_floor"] < 0 or st["asof_floor"] > st["max_day"]:
        raise e422()
    for _fl in ("known_floor", "scan_floor"):
        if not is_int(st.get(_fl)) or st[_fl] < 0 or st[_fl] > st["max_day"]:
            raise e422()
    if not is_int(st.get("seq_counter")) or st["seq_counter"] < 0:
        raise e422()
    if not isinstance(st.get("day_seq_log"), list):
        raise e422()
    _prev_seq = -1
    for _ent in st["day_seq_log"]:
        if not isinstance(_ent, list) or len(_ent) != 2 or not is_int(_ent[0]) or not is_int(_ent[1]):
            raise e422()
        if _ent[0] <= _prev_seq or _ent[0] >= st["seq_counter"] or _ent[1] < 0:
            raise e422()
        _prev_seq = _ent[0]
    teams = st["teams"]
    if not isinstance(teams, dict):
        raise e422()
    current_tokens = []
    for tid, t in teams.items():
        v_id(tid)
        if not isinstance(t, dict) or set(t.keys()) != {"team_id", "token"}:
            raise e422()
        if t["team_id"] != tid or not is_nonempty_str(t["token"]):
            raise e422()
        current_tokens.append(t["token"])
    sp = st["special_tokens"]
    if not isinstance(sp, dict) or set(sp.keys()) != {"feed", "scanner", "ops"}:
        raise e422()
    for role in ("feed", "scanner", "ops"):
        v = sp[role]
        if v is None:
            if teams:
                raise e422()
            continue
        if not is_nonempty_str(v):
            raise e422()
        current_tokens.append(v)
    if len(current_tokens) != len(set(current_tokens)):
        raise e422()
    ever = st["ever_tokens"]
    if not isinstance(ever, dict):
        raise e422()
    for tok, val in ever.items():
        if not is_nonempty_str(tok) or val != 1 or isinstance(val, bool):
            raise e422()
    for tok in current_tokens:
        if tok not in ever:
            raise e422()
    releases = st["releases"]
    if not isinstance(releases, dict):
        raise e422()
    for comp, vers in releases.items():
        eco, pkg = split_pkey(comp)
        if eco not in ECOSYSTEMS:
            raise e422()
        v_package(pkg)
        if not isinstance(vers, dict):
            raise e422()
        for cid, rel in vers.items():
            if not isinstance(rel, dict) or set(rel.keys()) != {"text", "day", "yanked_day", "requires"}:
                raise e422()
            reqs = rel["requires"]
            if not isinstance(reqs, list) or len(reqs) > 10:
                raise e422()
            seen_req = set()
            for rq in reqs:
                if not isinstance(rq, dict) or set(rq.keys()) != {"package", "range"}:
                    raise e422()
                v_package(rq["package"])
                if rq["package"] == pkg or rq["package"] in seen_req:
                    raise e422()
                seen_req.add(rq["package"])
                v_ranges_eco([rq["range"]], eco)
            v_version_eco(eco, rel["text"])
            if cid != cid_of(eco, rel["text"]):
                raise e422()
            if not is_int(rel["day"]) or rel["day"] < 0:
                raise e422()
            yd = rel["yanked_day"]
            if yd is not None and (not is_int(yd) or yd < rel["day"]):
                raise e422()
    advisories = st["advisories"]
    if not isinstance(advisories, dict):
        raise e422()
    for aid, a in advisories.items():
        v_id(aid)
        if not isinstance(a, dict) or set(a.keys()) != {
            "advisory_id", "ecosystem", "package", "ranges", "severity",
            "likelihood", "published_day", "exploited_day", "amendments",
            "amended_day", "withdrawn_day", "withdrawn_seq", "published_seq",
            "exploited_seq", "published_ranges", "published_severity",
        }:
            raise e422()
        if a["advisory_id"] != aid or a["ecosystem"] not in ECOSYSTEMS:
            raise e422()
        v_package(a["package"])
        v_ranges_eco(a["ranges"], a["ecosystem"])
        if not is_int(a["severity"]) or not (0 <= a["severity"] <= 100):
            raise e422()
        if not is_int(a["likelihood"]) or not (0 <= a["likelihood"] <= 1000):
            raise e422()
        if not is_int(a["published_day"]) or a["published_day"] < 0:
            raise e422()
        ed = a["exploited_day"]
        if ed is not None and (not is_int(ed) or ed < a["published_day"]):
            raise e422()
        if not is_int(a["published_seq"]) or a["published_seq"] < -1:
            raise e422()
        v_ranges_eco(a["published_ranges"], a["ecosystem"])
        if not is_int(a["published_severity"]) or not (0 <= a["published_severity"] <= 100):
            raise e422()
        if a["exploited_seq"] is None:
            if a["exploited_day"] is not None:
                raise e422()
        elif not is_int(a["exploited_seq"]) or a["exploited_seq"] < -1:
            raise e422()
        ams = a["amendments"]
        if not isinstance(ams, list):
            raise e422()
        _last_am_day = None
        _last_am_seq = None
        for am in ams:
            if not isinstance(am, dict) or set(am.keys()) != {"day", "seq", "ranges", "severity"}:
                raise e422()
            if not is_int(am["day"]) or am["day"] < a["published_day"]:
                raise e422()
            if not is_int(am["seq"]) or am["seq"] < -1:
                raise e422()
            if _last_am_day is not None and (am["day"], am["seq"]) < (_last_am_day, _last_am_seq):
                raise e422()
            _last_am_day, _last_am_seq = am["day"], am["seq"]
            if am["ranges"] is None and am["severity"] is None:
                raise e422()
            if am["ranges"] is not None:
                v_ranges_eco(am["ranges"], a["ecosystem"])
            if am["severity"] is not None and (not is_int(am["severity"]) or not (0 <= am["severity"] <= 100)):
                raise e422()
        if ams:
            if a["amended_day"] != ams[-1]["day"]:
                raise e422()
            _lr = [x for x in ams if x["ranges"] is not None]
            if _lr and _lr[-1]["ranges"] != a["ranges"]:
                raise e422()
            _ls = [x for x in ams if x["severity"] is not None]
            if _ls and _ls[-1]["severity"] != a["severity"]:
                raise e422()
        elif a["amended_day"] is not None:
            raise e422()
        if a["withdrawn_day"] is None:
            if a["withdrawn_seq"] is not None:
                raise e422()
        else:
            if not is_int(a["withdrawn_day"]) or a["withdrawn_day"] < a["published_day"]:
                raise e422()
            if not is_int(a["withdrawn_seq"]) or a["withdrawn_seq"] < -1:
                raise e422()
            for am in ams:
                if am["day"] > a["withdrawn_day"]:
                    raise e422()
    deps = st["deployments"]
    if not isinstance(deps, dict):
        raise e422()
    for did, d in deps.items():
        v_id(did)
        if not isinstance(d, dict) or set(d.keys()) != {
            "deployment_id", "team_id", "criticality", "windows", "packages",
            "last_scan_day", "changes", "scan_history", "base_criticality",
            "base_windows",
        }:
            raise e422()
        if d["deployment_id"] != did or d["team_id"] not in teams:
            raise e422()
        v_criticality(d["criticality"])
        v_windows(d["windows"])
        v_criticality(d["base_criticality"])
        v_windows(d["base_windows"])
        if not isinstance(d["scan_history"], list):
            raise e422()
        last_scan_day_seen = -1
        for sh in d["scan_history"]:
            if not isinstance(sh, dict) or set(sh.keys()) != {"day", "packages", "seq"}:
                raise e422()
            if not is_int(sh["day"]) or sh["day"] < 0 or not is_int(sh["seq"]) or sh["seq"] < -1:
                raise e422()
            if not isinstance(sh["packages"], dict):
                raise e422()
            for comp2, ver2 in sh["packages"].items():
                eco2, pkg2 = split_pkey(comp2)
                if eco2 not in ECOSYSTEMS:
                    raise e422()
                v_package(pkg2)
                v_version_eco(eco2, ver2)
                if cid_of(eco2, ver2) not in releases.get(comp2, {}):
                    raise e422()
        if not isinstance(d["packages"], dict):
            raise e422()
        for comp, ver in d["packages"].items():
            eco, pkg = split_pkey(comp)
            if eco not in ECOSYSTEMS:
                raise e422()
            v_package(pkg)
            v_version_eco(eco, ver)
            if cid_of(eco, ver) not in releases.get(comp, {}):
                raise e422()
        lsd = d["last_scan_day"]
        if lsd is not None and (not is_int(lsd) or lsd < 0):
            raise e422()
        if not isinstance(d["changes"], list):
            raise e422()
        last_day = -1
        for ch in d["changes"]:
            if not isinstance(ch, dict) or set(ch.keys()) != {"day", "criticality", "windows", "seq"}:
                raise e422()
            if not is_int(ch["seq"]) or ch["seq"] < -1:
                raise e422()
            if not is_int(ch["day"]) or ch["day"] < last_day:
                raise e422()
            last_day = ch["day"]
            if ch["criticality"] is None and ch["windows"] is None:
                raise e422()
            if ch["criticality"] is not None:
                v_criticality(ch["criticality"])
            if ch["windows"] is not None:
                v_windows(ch["windows"])
    exposures = st["exposures"]
    if not isinstance(exposures, dict):
        raise e422()
    for did, by_adv in exposures.items():
        if did not in deps or not isinstance(by_adv, dict):
            raise e422()
        for aid, e in by_adv.items():
            if aid not in advisories or not isinstance(e, dict):
                raise e422()
            if set(e.keys()) != {
                "deployment_id", "advisory_id", "ecosystem", "package",
                "version", "opened_day", "fix_by",
            }:
                raise e422()
            adv = advisories[aid]
            dep = deps[did]
            comp = pkey(adv["ecosystem"], adv["package"])
            if (
                e["deployment_id"] != did or e["advisory_id"] != aid
                or e["ecosystem"] != adv["ecosystem"] or e["package"] != adv["package"]
                or dep["packages"].get(comp) != e["version"]
            ):
                raise e422()
            v_version_eco(adv["ecosystem"], e["version"])
            if not any(range_contains_eco(adv["ecosystem"],
                                           ver_key(adv["ecosystem"], e["version"]), r)
                       for r in adv["ranges"]):
                raise e422()
            if not is_int(e["opened_day"]) or e["opened_day"] < 0:
                raise e422()
            if e["fix_by"] != e["opened_day"] + fix_by_delta(adv["severity"]):
                raise e422()
    plans = st["plans"]
    if not isinstance(plans, dict):
        raise e422()
    for day_key, p in plans.items():
        if not isinstance(p, dict) or set(p.keys()) != {"day", "slots", "upgrades"}:
            raise e422()
        if not is_int(p["day"]) or p["day"] < 0 or str(p["day"]) != day_key:
            raise e422()
        if not is_int(p["slots"]) or not (0 <= p["slots"] <= 1000):
            raise e422()
        if not isinstance(p["upgrades"], list):
            raise e422()
        seen = set()
        for u in p["upgrades"]:
            if not isinstance(u, dict) or set(u.keys()) != {
                "deployment_id", "ecosystem", "package", "version",
            }:
                raise e422()
            if u["deployment_id"] not in deps or u["ecosystem"] not in ECOSYSTEMS:
                raise e422()
            v_package(u["package"])
            v_version_eco(u["ecosystem"], u["version"])
            comp = pkey(u["ecosystem"], u["package"])
            if cid_of(u["ecosystem"], u["version"]) not in releases.get(comp, {}):
                raise e422()
            if (u["deployment_id"], comp) in seen:
                raise e422()
            seen.add((u["deployment_id"], comp))
    freezes = st["freezes"]
    if not isinstance(freezes, dict):
        raise e422()
    for did, lst in freezes.items():
        if did not in deps or not isinstance(lst, list):
            raise e422()
        for f in lst:
            if not isinstance(f, dict) or set(f.keys()) != {"from", "until", "day"}:
                raise e422()
            if not is_int(f["from"]) or not is_int(f["until"]) or not is_int(f["day"]):
                raise e422()
            if f["from"] < f["day"] or f["until"] < f["from"] or f["day"] < 0:
                raise e422()
    hist = st["exposure_history"]
    if not isinstance(hist, dict):
        raise e422()
    for did, by_adv in hist.items():
        if did not in deps or not isinstance(by_adv, dict):
            raise e422()
        for aid, ivs in by_adv.items():
            if aid not in advisories or not isinstance(ivs, list):
                raise e422()
            prev_closed = 0
            prev_open = None
            for iv in ivs:
                if not isinstance(iv, dict) or set(iv.keys()) != {"opened_day", "closed_day"}:
                    raise e422()
                if not is_int(iv["opened_day"]) or iv["opened_day"] < 0:
                    raise e422()
                if prev_open is not None and iv["opened_day"] < prev_closed:
                    raise e422()
                cd = iv["closed_day"]
                if cd is not None and (not is_int(cd) or cd < iv["opened_day"]):
                    raise e422()
                prev_closed = cd if cd is not None else 10**18
                prev_open = iv["opened_day"]
    accs = st["acceptances"]
    if not isinstance(accs, list):
        raise e422()
    for acc in accs:
        if not isinstance(acc, dict) or set(acc.keys()) != {
            "deployment_id", "advisory_id", "from", "until", "seq",
        }:
            raise e422()
        if acc["deployment_id"] not in deps or acc["advisory_id"] not in advisories:
            raise e422()
        if not is_int(acc["from"]) or not is_int(acc["until"]) or not is_int(acc["seq"]):
            raise e422()
        if acc["from"] < 0 or acc["until"] < acc["from"] or acc["seq"] < -1:
            raise e422()
    idem = st["idempotency"]
    if not isinstance(idem, dict):
        raise e422()
    for caller_key, by_key in idem.items():
        if not isinstance(caller_key, str) or not isinstance(by_key, dict):
            raise e422()
        for k, rec in by_key.items():
            if not isinstance(k, str) or not (1 <= len(k) <= 200):
                raise e422()
            if not isinstance(rec, dict) or set(rec.keys()) != {
                "path", "fingerprint", "status", "response",
            }:
                raise e422()
            if not isinstance(rec["path"], str) or not rec["path"].startswith("/"):
                raise e422()
            if not isinstance(rec["fingerprint"], str):
                raise e422()
            if not is_int(rec["status"]) or not (100 <= rec["status"] <= 599):
                raise e422()
            if not isinstance(rec["response"], dict):
                raise e422()


# ------------------------------------------------------------------- service
class Service:
    def __init__(self, state=None, persist=None):
        self.state = state if state is not None else empty_state()
        self.persist = persist if persist is not None else (lambda event: None)
        self._version = 0
        self._summary_cache = None
        self._current_seq = None
        self._asof_perm = {}
        self._asof_frontier = {}
        self._asof_summary_perm = {}
        self._asof_summary_frontier = {}
        self._known_rows_cache = {}
        self._known_summary_cache = {}

    # ------------------------------------------------------------- helpers
    def max_day(self):
        return self.state["max_day"]

    def caller_for_token(self, token):
        if not is_nonempty_str(token):
            return None
        sp = self.state["special_tokens"]
        if token == sp.get("feed"):
            return {"kind": "feed", "key": "feed", "team_id": None}
        if token == sp.get("scanner"):
            return {"kind": "scanner", "key": "scanner", "team_id": None}
        if token == sp.get("ops"):
            return {"kind": "ops", "key": "ops", "team_id": None}
        for tid, t in self.state["teams"].items():
            if t["token"] == token:
                return {"kind": "team", "key": "team:" + tid, "team_id": tid}
        return None

    def authenticate(self, headers, token_override=None):
        if token_override is not None:
            token = token_override
            caller = self.caller_for_token(token)
            if caller is None:
                raise ApiError(401, "unauthenticated")
            return caller, token
        auth = headers.get("authorization")
        if auth is None:
            raise ApiError(401, "unauthenticated")
        parts = auth.strip().split(None, 1)
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
            raise ApiError(401, "unauthenticated")
        token = parts[1].strip()
        caller = self.caller_for_token(token)
        if caller is None:
            raise ApiError(401, "unauthenticated")
        return caller, token

    @staticmethod
    def require_role(caller, allowed):
        if caller["kind"] not in allowed:
            raise ApiError(403, "forbidden")

    @staticmethod
    def parse_json_body(raw, parsed=_UNSET):
        if parsed is not _UNSET:
            body = parsed
        else:
            if raw is None or len(raw) == 0:
                raise e422()
            try:
                body = json.loads(raw.decode("utf-8"))
            except Exception:
                raise e422()
        if not isinstance(body, dict):
            raise e422()
        return body

    def deployment_obj(self, dep):
        entries = []
        for comp in dep["packages"].keys():
            eco, pkg = split_pkey(comp)
            entries.append({"ecosystem": eco, "package": pkg,
                            "version": dep["packages"][comp]})
        entries.sort(key=lambda e: (e["ecosystem"], e["package"]))
        return {
            "deployment_id": dep["deployment_id"],
            "team_id": dep["team_id"],
            "criticality": dep["criticality"],
            "windows": list(dep["windows"]),
            "packages": entries,
            "last_scan_day": dep["last_scan_day"],
        }

    @staticmethod
    def advisory_obj(adv):
        return {
            "advisory_id": adv["advisory_id"],
            "ecosystem": adv["ecosystem"],
            "package": adv["package"],
            "ranges": copy.deepcopy(adv["ranges"]),
            "severity": adv["severity"],
            "likelihood": adv["likelihood"],
            "published_day": adv["published_day"],
            "exploited_day": adv["exploited_day"],
            "amended_day": adv.get("amended_day"),
            "withdrawn_day": adv.get("withdrawn_day"),
        }

    def error_body(self, code):
        return {"error": {"code": code, "message": code}}

    def _runs_at_moment(self, dep, moment, seq_cutoff=None):
        best = None
        best_key = None
        for idx, entry in enumerate(dep["scan_history"]):
            if seq_cutoff is not None and entry["seq"] >= seq_cutoff:
                continue
            key = (entry["day"], entry["seq"], idx)
            if key <= moment and (best_key is None or key >= best_key):
                best = entry
                best_key = key
        return dict(best["packages"]) if best is not None else {}

    def _adv_at(self, adv, moment, seq_cutoff=None):
        """(ranges, severity) of adv at moment (day,seq,sub), or None if it
        covers nothing then (before publication / after withdrawal)."""
        if seq_cutoff is not None and adv["published_seq"] >= seq_cutoff:
            return None
        if (adv["published_day"], adv["published_seq"], 0) > moment:
            return None
        if adv["withdrawn_day"] is not None:
            if seq_cutoff is None or adv["withdrawn_seq"] < seq_cutoff:
                if (adv["withdrawn_day"], adv["withdrawn_seq"], 999) <= moment:
                    return None
        ranges = adv["published_ranges"]
        severity = adv["published_severity"]
        ams = sorted(adv["amendments"], key=lambda a: (a["day"], a["seq"]))
        for i, am in enumerate(ams):
            if seq_cutoff is not None and am["seq"] >= seq_cutoff:
                continue
            if (am["day"], am["seq"], 100 + i) <= moment:
                if am["ranges"] is not None:
                    ranges = am["ranges"]
                if am["severity"] is not None:
                    severity = am["severity"]
        return (ranges, severity)

    def _compute_intervals(self, dep_id, adv_id, seq_cutoff=None):
        dep = self.state["deployments"][dep_id]
        adv = self.state["advisories"][adv_id]
        comp = pkey(adv["ecosystem"], adv["package"])
        eco = adv["ecosystem"]
        seg_entries = []
        for idx, entry in enumerate(dep["scan_history"]):
            if seq_cutoff is not None and entry["seq"] >= seq_cutoff:
                continue
            seg_entries.append(((entry["day"], entry["seq"], idx),
                                entry["packages"].get(comp)))
        seg_entries.sort(key=lambda t: t[0])
        segments = []
        for moment, val in seg_entries:
            if not segments or segments[-1][1] != val:
                segments.append((moment, val))
        moments = set(m for m, _v in segments)

        def _adv_moment(day, seq, sub):
            if seq_cutoff is not None and seq >= seq_cutoff:
                return None
            return (day, seq, sub)

        pm = _adv_moment(adv["published_day"], adv["published_seq"], 0)
        if pm is not None:
            moments.add(pm)
        ams = sorted(adv["amendments"], key=lambda a: (a["day"], a["seq"]))
        for i, am in enumerate(ams):
            mm = _adv_moment(am["day"], am["seq"], 100 + i)
            if mm is not None:
                moments.add(mm)
        if adv["withdrawn_day"] is not None:
            wm = _adv_moment(adv["withdrawn_day"], adv["withdrawn_seq"], 999)
            if wm is not None:
                moments.add(wm)
        intervals = []
        holding = False
        start_day = None
        seg_idx = -1
        for moment in sorted(moments):
            while seg_idx + 1 < len(segments) and segments[seg_idx + 1][0] <= moment:
                seg_idx += 1
            val = segments[seg_idx][1] if seg_idx >= 0 else None
            state_at = self._adv_at(adv, moment, seq_cutoff)
            h = False
            if state_at is not None and val is not None:
                h = any(range_contains_eco(eco, ver_key(eco, val), r) for r in state_at[0])
            if h and not holding:
                start_day = moment[0]
                holding = True
            elif not h and holding:
                intervals.append({"opened_day": start_day, "closed_day": moment[0]})
                holding = False
        if holding:
            intervals.append({"opened_day": start_day, "closed_day": None})
        return intervals

    def _sync_pair(self, dep_id, adv_id):
        st = self.state
        adv = st["advisories"].get(adv_id)
        if adv is None:
            return
        intervals = self._compute_intervals(dep_id, adv_id, None)
        hist = st["exposure_history"]
        if intervals:
            hist.setdefault(dep_id, {})[adv_id] = intervals
        elif dep_id in hist:
            hist[dep_id].pop(adv_id, None)
            if not hist[dep_id]:
                hist.pop(dep_id, None)
        open_map = st["exposures"].setdefault(dep_id, {})
        comp = pkey(adv["ecosystem"], adv["package"])
        dep = st["deployments"][dep_id]
        ver = dep["packages"].get(comp)
        if intervals and intervals[-1]["closed_day"] is None and ver is not None:
            opened = intervals[-1]["opened_day"]
            open_map[adv_id] = {
                "deployment_id": dep_id,
                "advisory_id": adv_id,
                "ecosystem": adv["ecosystem"],
                "package": adv["package"],
                "version": ver,
                "opened_day": opened,
                "fix_by": opened + fix_by_delta(adv["severity"]),
            }
        else:
            open_map.pop(adv_id, None)
        if not open_map:
            st["exposures"].pop(dep_id, None)

    def _sync_dep_comps(self, dep_id, comps):
        by_comp = {}
        for aid, adv in self.state["advisories"].items():
            by_comp.setdefault(pkey(adv["ecosystem"], adv["package"]), []).append(aid)
        for comp in comps:
            for aid in by_comp.get(comp, []):
                self._sync_pair(dep_id, aid)

    def _accepted_until(self, dep_id, adv_id, day, seq_cutoff=None):
        best = None
        for acc in self.state["acceptances"]:
            if seq_cutoff is not None and acc["seq"] >= seq_cutoff:
                continue
            if acc["deployment_id"] == dep_id and acc["advisory_id"] == adv_id \
                    and acc["from"] <= day <= acc["until"]:
                if best is None or acc["until"] > best:
                    best = acc["until"]
        return best

    def _accepted_map(self, day, seq_cutoff=None):
        out = {}
        for acc in self.state["acceptances"]:
            if seq_cutoff is not None and acc["seq"] >= seq_cutoff:
                continue
            if acc["from"] <= day <= acc["until"]:
                k = (acc["deployment_id"], acc["advisory_id"])
                if k not in out or acc["until"] > out[k]:
                    out[k] = acc["until"]
        return out

    def exposure_obj(self, exp, adv, via=None, accepted_until=_UNSET):
        if via is None:
            dep = self.state["deployments"].get(exp["deployment_id"])
            via = self.via_for(dep["packages"], pkey(exp["ecosystem"], exp["package"])) if dep else []
        if accepted_until is _UNSET:
            accepted_until = self._accepted_until(
                exp["deployment_id"], exp["advisory_id"], self.max_day(), None)
        fix_by = exp["opened_day"] + fix_by_delta(adv["severity"])
        return {
            "deployment_id": exp["deployment_id"],
            "advisory_id": exp["advisory_id"],
            "ecosystem": exp["ecosystem"],
            "package": exp["package"],
            "version": exp["version"],
            "via": via,
            "accepted_until": accepted_until,
            "opened_day": exp["opened_day"],
            "fix_by": fix_by,
            "exploited": adv["exploited_day"] is not None,
            "overdue": accepted_until is None and self.max_day() > fix_by,
        }

    def requires_of(self, comp, version_text):
        """[(required_comp, range_obj)] listed by the release of comp at
        version_text (equivalence lookup), [] if none/not released."""
        eco, pkg = split_pkey(comp)
        rel = self.state["releases"].get(comp, {}).get(cid_of(eco, version_text))
        if rel is None:
            return []
        return [(pkey(eco, rq["package"]), rq["range"]) for rq in rel["requires"]]

    def _via_index(self, packages):
        preds = {}
        required_by_other = set()
        for comp, ver in packages.items():
            for rcomp, _rng in self.requires_of(comp, ver):
                if rcomp in packages:
                    preds.setdefault(rcomp, set()).add(comp)
                    if rcomp != comp:
                        required_by_other.add(rcomp)
        top = set(packages.keys()) - required_by_other
        return preds, top

    @staticmethod
    def _via_from_index(index, target_comp):
        if target_comp is None:
            return []
        preds, top = index
        seen = {target_comp}
        stack = [target_comp]
        while stack:
            cur = stack.pop()
            for pre in preds.get(cur, ()):
                if pre not in seen:
                    seen.add(pre)
                    stack.append(pre)
        names = set()
        for comp in seen:
            if comp in top:
                names.add(split_pkey(comp)[1])
        return sorted(names)

    def via_for(self, packages, target_comp):
        if target_comp not in packages:
            return []
        return self._via_from_index(self._via_index(packages), target_comp)

    def _runs_at(self, dep, as_of, seq_cutoff=None):
        best = None
        best_key = None
        for idx, entry in enumerate(dep["scan_history"]):
            if seq_cutoff is not None and entry["seq"] >= seq_cutoff:
                continue
            if entry["day"] > as_of:
                continue
            key = (entry["day"], entry["seq"], idx)
            if best_key is None or key >= best_key:
                best = entry
                best_key = key
        if best is None:
            return {}, None
        return best["packages"], best["day"]

    def _crit_windows_at(self, dep, as_of, seq_cutoff=None):
        crit = dep["base_criticality"]
        windows = list(dep["base_windows"])
        for ch in sorted(dep["changes"], key=lambda c: (c["day"], c["seq"])):
            if ch["day"] > as_of:
                continue
            if seq_cutoff is not None and ch["seq"] >= seq_cutoff:
                continue
            if ch["criticality"] is not None:
                crit = ch["criticality"]
            if ch["windows"] is not None:
                windows = list(ch["windows"])
        return crit, windows

    def _parse_as_of(self, query):
        if "as_of" not in query:
            return None
        raw_vals = query["as_of"]
        raw = raw_vals[0] if raw_vals else ""
        if re.match(r"^-?[0-9]+$", raw) is None:
            raise e422()
        v = int(raw)
        if v < 0 or v > self.max_day() or v < self.state["asof_floor"]:
            raise e422()
        return v

    def _parse_known(self, query, as_of):
        """Returns (known_value, cutoff_seq) or (None, None) if absent.
        cutoff_seq is None when no accepted request has day>known yet."""
        if "known" not in query:
            return None, None
        if as_of is None:
            raise e422()
        raw_vals = query["known"]
        raw = raw_vals[0] if raw_vals else ""
        if re.match(r"^-?[0-9]+$", raw) is None:
            raise e422()
        kv = int(raw)
        if kv < as_of or kv > self.max_day() or kv < self.state["known_floor"]:
            raise e422()
        cutoff = None
        for seq, d in self.state["day_seq_log"]:
            if d > kv:
                cutoff = seq
                break
        return kv, cutoff

    def _deployment_obj_at(self, dep, as_of):
        crit, windows = self._crit_windows_at(dep, as_of)
        runs, last_day = self._runs_at(dep, as_of)
        entries = []
        for comp, ver in runs.items():
            eco, pkg = split_pkey(comp)
            entries.append({"ecosystem": eco, "package": pkg, "version": ver})
        entries.sort(key=lambda e: (e["ecosystem"], e["package"]))
        return {
            "deployment_id": dep["deployment_id"],
            "team_id": dep["team_id"],
            "criticality": crit,
            "windows": windows,
            "packages": entries,
            "last_scan_day": last_day,
        }

    def _clear_asof_caches(self):
        self._asof_perm.clear()
        self._asof_frontier.clear()
        self._asof_summary_perm.clear()
        self._asof_summary_frontier.clear()

    def _historical_rows_cached(self, as_of, known=None, cutoff=None):
        if known is not None:
            ckey = (as_of, known, cutoff if cutoff is not None else -2)
            if ckey in self._known_rows_cache:
                return self._known_rows_cache[ckey]
            rows = self._historical_rows(as_of, cutoff)
            if len(self._known_rows_cache) >= 32:
                self._known_rows_cache.clear()
                self._known_summary_cache.clear()
            self._known_rows_cache[ckey] = rows
            return rows
        if as_of in self._asof_perm:
            return self._asof_perm[as_of]
        if as_of < self.max_day():
            rows = self._historical_rows(as_of)
            if len(self._asof_perm) >= 32:
                self._asof_perm.clear()
                self._asof_summary_perm.clear()
            self._asof_perm[as_of] = rows
            return rows
        key = (self._version, as_of)
        if key in self._asof_frontier:
            return self._asof_frontier[key]
        rows = self._historical_rows(as_of)
        self._asof_frontier.clear()
        self._asof_frontier[key] = rows
        return rows

    def _historical_rows(self, as_of, seq_cutoff=None):
        """[(dep_id, adv_id, row_dict, adv, fix_by, dep)] open at end of as_of.
        seq_cutoff None: as known now (stored intervals).  Otherwise the
        known view: intervals recomputed from timelines filtered by seq."""
        rows = []
        INF = 10 ** 18
        if seq_cutoff is None:
            hist = self.state["exposure_history"]
            for dep_id in sorted(hist.keys()):
                dep = self.state["deployments"][dep_id]
                runs, _lsd = self._runs_at(dep, as_of)
                via_index = self._via_index(runs) if runs else ({}, set())
                for aid in sorted(hist[dep_id].keys()):
                    adv = self.state["advisories"][aid]
                    for iv in hist[dep_id][aid]:
                        if iv["opened_day"] <= as_of and (iv["closed_day"] is None or iv["closed_day"] > as_of):
                            comp = pkey(adv["ecosystem"], adv["package"])
                            ver = runs.get(comp)
                            if ver is None:
                                break
                            at = self._adv_at(adv, (as_of, INF, INF), None)
                            if at is None:
                                break
                            fix_by = iv["opened_day"] + fix_by_delta(at[1])
                            acc_until = self._accepted_until(dep_id, aid, as_of, None)
                            row = {
                                "deployment_id": dep_id,
                                "advisory_id": aid,
                                "ecosystem": adv["ecosystem"],
                                "package": adv["package"],
                                "version": ver,
                                "via": self._via_from_index(via_index, comp),
                                "accepted_until": acc_until,
                                "opened_day": iv["opened_day"],
                                "fix_by": fix_by,
                                "exploited": adv["exploited_day"] is not None and adv["exploited_day"] <= as_of,
                                "overdue": acc_until is None and as_of > fix_by,
                            }
                            rows.append((dep_id, aid, row, adv, fix_by, dep))
                            break
            return rows
        # known view: recompute intervals from seq-filtered timelines
        adv_by_comp = {}
        for aid2, adv2 in self.state["advisories"].items():
            adv_by_comp.setdefault(pkey(adv2["ecosystem"], adv2["package"]), []).append(aid2)
        for dep_id in sorted(self.state["deployments"].keys()):
            dep = self.state["deployments"][dep_id]
            runs, _lsd = self._runs_at(dep, as_of, seq_cutoff)
            if not runs:
                continue
            via_index = self._via_index(runs)
            comps = set()
            for entry in dep["scan_history"]:
                if entry["seq"] < seq_cutoff or seq_cutoff is None:
                    comps.update(entry["packages"].keys())
            cand_aids = set()
            for comp in comps:
                cand_aids.update(adv_by_comp.get(comp, []))
            for aid in sorted(cand_aids):
                adv = self.state["advisories"][aid]
                comp = pkey(adv["ecosystem"], adv["package"])
                ver = runs.get(comp)
                if ver is None:
                    continue
                covering = None
                for iv in self._compute_intervals(dep_id, aid, seq_cutoff):
                    if iv["opened_day"] <= as_of and (iv["closed_day"] is None or iv["closed_day"] > as_of):
                        covering = iv
                        break
                if covering is None:
                    continue
                at = self._adv_at(adv, (as_of, INF, INF), seq_cutoff)
                if at is None:
                    continue
                fix_by = covering["opened_day"] + fix_by_delta(at[1])
                acc_until = self._accepted_until(dep_id, aid, as_of, seq_cutoff)
                exploited = (
                    adv["exploited_day"] is not None
                    and adv["exploited_seq"] is not None
                    and adv["exploited_seq"] < seq_cutoff
                    and adv["exploited_day"] <= as_of
                )
                row = {
                    "deployment_id": dep_id,
                    "advisory_id": aid,
                    "ecosystem": adv["ecosystem"],
                    "package": adv["package"],
                    "version": ver,
                    "via": self._via_from_index(via_index, comp),
                    "accepted_until": acc_until,
                    "opened_day": covering["opened_day"],
                    "fix_by": fix_by,
                    "exploited": exploited,
                    "overdue": acc_until is None and as_of > fix_by,
                }
                rows.append((dep_id, aid, row, adv, fix_by, dep))
        rows.sort(key=lambda t: (t[0], t[1]))
        return rows

    @staticmethod
    def weight_on(criticality, severity, exploited_day, fix_by, day):
        w = criticality * severity
        if exploited_day is not None and exploited_day <= day:
            w *= 10
        if day > fix_by:
            w *= 5
        return w

    # ----------------------------------------------------- idempotent flow
    def _seq(self):
        return self._current_seq if self._current_seq is not None else -1

    def idempotent(self, caller, token, path, body, headers, replay,
                   validate, execute, stale_min_day=None):
        """validate(body)->data; execute(data)->(status,obj) applying effects.

        Refusals returned by execute (status>=400) are recorded too.
        """
        data = validate(body)  # 422 before repeat stage
        key = headers.get("idempotency-key")
        if not isinstance(key, str) or not (1 <= len(key) <= 200):
            raise e422()
        fingerprint = canon(body)
        by_key = self.state["idempotency"].setdefault(caller["key"], {})
        rec = by_key.get(key)
        if rec is not None:
            if rec["path"] == path and rec["fingerprint"] == fingerprint:
                return rec["status"], copy.deepcopy(rec["response"])
            return 409, self.error_body("idempotency_key_reuse")

        seq_used = self.state["seq_counter"]

        def finalize(status, obj):
            by_key[key] = {
                "path": path,
                "fingerprint": fingerprint,
                "status": status,
                "response": copy.deepcopy(obj),
            }
            if status in (200, 201):
                self.state["seq_counter"] = seq_used + 1
                self.state["day_seq_log"].append([seq_used, data["day"]])
            if not replay:
                self.persist({
                    "type": "req",
                    "method": "POST",
                    "path": path,
                    "token": token,
                    "key": key,
                    "body": copy.deepcopy(body),
                    "status": status,
                    "response": copy.deepcopy(obj),
                })
            return status, obj

        day = data["day"]
        min_day = stale_min_day if stale_min_day is not None else self.max_day()
        self._current_seq = seq_used
        try:
            if day < min_day:
                return finalize(409, self.error_body("stale_time"))
            status, obj = execute(data)
            return finalize(status, obj)
        finally:
            self._current_seq = None

    def touch_day(self, day):
        # every successful mutation calls this; bump version for caches
        self._version += 1
        if day > self.state["max_day"]:
            self.state["max_day"] = day

    # ------------------------------------------------------------ endpoints
    def handle(self, method, path, query, headers, raw=None,
               parsed_body=_UNSET, token_override=None, replay=False):
        try:
            return self._dispatch(method, path, query or {}, headers or {},
                                  raw, parsed_body, token_override, replay)
        except ApiError as exc:
            return exc.status, {"error": {"code": exc.code, "message": exc.message}}
        except Exception:
            traceback.print_exc(file=sys.stderr)
            return 500, {"error": {"code": "internal_error", "message": "internal_error"}}

    def _dispatch(self, method, path, query, headers, raw, parsed, token_override, replay):
        seg = [s for s in path.split("/") if s != ""]
        # segments are already URL-decoded by the HTTP layer

        if seg == ["health"]:
            if method != "GET":
                raise e404()
            return 200, {"status": "ok"}

        if seg[:1] == ["_test"]:
            return self._test(method, seg, headers, raw, parsed, replay)

        # ---- route matching (path patterns) ----
        route = None
        path_id = None
        if seg == ["tokens"] and method == "POST":
            route = "tokens"
        elif seg == ["releases"] and method == "POST":
            route = "releases"
        elif seg == ["advisories"] and method == "POST":
            route = "advisories"
        elif len(seg) == 2 and seg[0] == "advisories" and method == "GET":
            route, path_id = "get_advisory", seg[1]
        elif len(seg) == 3 and seg[0] == "advisories" and seg[2] == "exploited" and method == "POST":
            route, path_id = "exploited", seg[1]
        elif len(seg) == 2 and seg[0] == "deployments" and method == "GET":
            route, path_id = "get_deployment", seg[1]
        elif len(seg) == 3 and seg[0] == "deployments" and seg[2] == "scans" and method == "POST":
            route, path_id = "scans", seg[1]
        elif len(seg) == 3 and seg[0] == "deployments" and seg[2] == "changes" and method == "POST":
            route, path_id = "changes", seg[1]
        elif seg == ["exposures"] and method == "GET":
            route = "exposures"
        elif len(seg) == 3 and seg[0] == "advisories" and seg[2] == "amendments" and method == "POST":
            route, path_id = "amendments", seg[1]
        elif len(seg) == 3 and seg[0] == "advisories" and seg[2] == "withdrawal" and method == "POST":
            route, path_id = "withdrawal", seg[1]
        elif seg == ["acceptances"] and method == "POST":
            route = "acceptances"
        elif seg == ["yanks"] and method == "POST":
            route = "yanks"
        elif seg == ["freezes"] and method == "POST":
            route = "freezes"
        elif seg == ["plans"] and method == "POST":
            route = "plans"
        elif seg == ["summary"] and method == "GET":
            route = "summary"
        if route is None:
            raise e404()

        # ---- auth + permission ----
        caller, token = self.authenticate(headers, token_override)
        allowed = {
            "tokens": {"ops"},
            "releases": {"feed"},
            "advisories": {"feed"},
            "exploited": {"feed"},
            "get_advisory": {"ops"},
            "scans": {"scanner"},
            "changes": {"ops"},
            "get_deployment": {"team", "ops"},
            "exposures": {"team", "ops"},
            "plans": {"ops"},
            "summary": {"ops"},
            "yanks": {"feed"},
            "freezes": {"team", "ops"},
            "amendments": {"feed"},
            "withdrawal": {"feed"},
            "acceptances": {"team", "ops"},
        }[route]
        self.require_role(caller, allowed)

        st = self.state

        # ---- path ids ----
        dep = None
        adv = None
        if route in ("get_deployment", "scans", "changes"):
            dep = st["deployments"].get(path_id)
            if dep is None:
                raise e404()
            if route == "get_deployment" and caller["kind"] == "team" \
                    and dep["team_id"] != caller["team_id"]:
                raise e404()
        if route in ("get_advisory", "exploited", "amendments", "withdrawal"):
            adv = st["advisories"].get(path_id)
            if adv is None:
                raise e404()

        # ---- GET endpoints (no body/idempotency/stale) ----
        if route == "get_deployment":
            as_of = self._parse_as_of(query)
            if as_of is None:
                return 200, {"deployment": self.deployment_obj(dep)}
            return 200, {"deployment": self._deployment_obj_at(dep, as_of)}
        if route == "get_advisory":
            return 200, {"advisory": self.advisory_obj(adv)}
        if route == "summary":
            _asof = self._parse_as_of(query)
            _known, _cutoff = self._parse_known(query, _asof)
            return 200, self._summary(_asof, _known, _cutoff)
        if route == "exposures":
            return 200, self._exposures(caller, query)

        # ---- POST endpoints: body stage ----
        body = self.parse_json_body(raw, parsed)

        if route == "releases":
            def validate(b):
                require_fields(b, {"package", "version", "day"}, {"ecosystem", "requires"})
                eco = v_ecosystem(b)
                pkg = v_package(b["package"])
                reqs = []
                if "requires" in b:
                    raw_reqs = b["requires"]
                    if not isinstance(raw_reqs, list) or len(raw_reqs) > 10:
                        raise e422()
                    seen_req = set()
                    for rq in raw_reqs:
                        if not isinstance(rq, dict) or set(rq.keys()) != {"package", "range"}:
                            raise e422()
                        rp = v_package(rq["package"])
                        if rp == pkg or rp in seen_req:
                            raise e422()
                        seen_req.add(rp)
                        rng = v_ranges_eco([rq["range"]], eco)[0]
                        reqs.append({"package": rp, "range": rng})
                return {"ecosystem": eco, "package": pkg,
                        "version": v_version_eco(eco, b["version"]), "day": v_day(b),
                        "requires": reqs}

            def execute(d):
                comp = pkey(d["ecosystem"], d["package"])
                rel = st["releases"].setdefault(comp, {})
                cid = cid_of(d["ecosystem"], d["version"])
                if cid in rel:
                    return 409, self.error_body("already_released")
                rel[cid] = {"text": d["version"], "day": d["day"], "yanked_day": None,
                            "requires": copy.deepcopy(d["requires"])}
                self.touch_day(d["day"])
                return 201, {"release": {"ecosystem": d["ecosystem"],
                                          "package": d["package"],
                                          "version": d["version"], "day": d["day"],
                                          "requires": copy.deepcopy(d["requires"])}}
            return self.idempotent(caller, token, path, body, headers, replay, validate, execute)

        if route == "advisories":
            def validate(b):
                require_fields(b, {"advisory_id", "package", "ranges",
                                     "severity", "likelihood", "day"}, {"ecosystem"})
                sev = b["severity"]
                lik = b["likelihood"]
                if not is_int(sev) or not (0 <= sev <= 100):
                    raise e422()
                if not is_int(lik) or not (0 <= lik <= 1000):
                    raise e422()
                eco = v_ecosystem(b)
                return {"advisory_id": v_id(b["advisory_id"]), "ecosystem": eco,
                        "package": v_package(b["package"]),
                        "ranges": v_ranges_eco(b["ranges"], eco),
                        "severity": sev, "likelihood": lik, "day": v_day(b)}

            def execute(d):
                if d["advisory_id"] in st["advisories"]:
                    return 409, self.error_body("already_exists")
                adv_obj = {
                    "advisory_id": d["advisory_id"], "ecosystem": d["ecosystem"],
                    "package": d["package"],
                    "ranges": d["ranges"], "severity": d["severity"],
                    "likelihood": d["likelihood"],
                    "published_day": d["day"], "exploited_day": None,
                    "published_ranges": copy.deepcopy(d["ranges"]),
                    "published_severity": d["severity"],
                    "amendments": [], "amended_day": None,
                    "withdrawn_day": None, "withdrawn_seq": None,
                    "published_seq": self._seq(), "exploited_seq": None,
                }
                st["advisories"][d["advisory_id"]] = adv_obj
                comp = pkey(d["ecosystem"], d["package"])
                self.touch_day(d["day"])
                for dep_id in list(st["deployments"].keys()):
                    if comp in st["deployments"][dep_id]["packages"]:
                        self._sync_pair(dep_id, d["advisory_id"])
                return 201, {"advisory": self.advisory_obj(adv_obj)}
            return self.idempotent(caller, token, path, body, headers, replay, validate, execute)

        if route == "exploited":
            def validate(b):
                require_fields(b, {"day"}, {"since"})
                day = v_day(b)
                since = None
                if "since" in b:
                    since = b["since"]
                    if not is_int(since) or since < 0 or since > day:
                        raise e422()
                return {"day": day, "since": since}

            def execute(d):
                if adv["withdrawn_day"] is not None:
                    return 409, self.error_body("withdrawn")
                if adv["exploited_day"] is not None:
                    return 409, self.error_body("already_exploited")
                if d["since"] is not None and d["since"] < adv["published_day"]:
                    return 409, self.error_body("before_publication")
                adv["exploited_day"] = d["since"] if d["since"] is not None else d["day"]
                adv["exploited_seq"] = self._seq()
                self.touch_day(d["day"])
                return 200, {"advisory": self.advisory_obj(adv)}
            return self.idempotent(caller, token, path, body, headers, replay, validate, execute)

        if route == "scans":
            def validate(b):
                require_fields(b, {"day", "packages"})
                day = v_day(b)
                pkgs = b["packages"]
                if not isinstance(pkgs, list):
                    raise e422()
                seen = set()
                items = []
                for it in pkgs:
                    if not isinstance(it, dict) or not {"package", "version"}.issubset(it.keys()) \
                            or not set(it.keys()).issubset({"package", "version", "ecosystem"}):
                        raise e422()
                    eco = v_ecosystem(it)
                    p = v_package(it["package"])
                    v = v_version_eco(eco, it["version"])
                    comp = pkey(eco, p)
                    if comp in seen:
                        raise e422()
                    seen.add(comp)
                    items.append({"ecosystem": eco, "package": p, "version": v})
                return {"day": day, "packages": items}

            def execute(d):
                for it in d["packages"]:
                    comp = pkey(it["ecosystem"], it["package"])
                    if cid_of(it["ecosystem"], it["version"]) not in st["releases"].get(comp, {}):
                        return 409, self.error_body("unknown_release")
                old_latest = dict(dep["packages"])
                inserted = {
                    pkey(it["ecosystem"], it["package"]): it["version"]
                    for it in d["packages"]
                }
                dep["scan_history"].append(
                    {"day": d["day"], "seq": self._seq(), "packages": dict(inserted)})
                new_latest = self._runs_at_moment(dep, (10 ** 18, 10 ** 18, 10 ** 18), None)
                dep["packages"] = new_latest
                if dep["last_scan_day"] is None or d["day"] > dep["last_scan_day"]:
                    dep["last_scan_day"] = d["day"]
                self.touch_day(d["day"])
                affected = set(old_latest) | set(new_latest) | set(inserted)
                self._sync_dep_comps(dep["deployment_id"], affected)
                return 200, {"deployment": self.deployment_obj(dep)}
            return self.idempotent(caller, token, path, body, headers, replay, validate, execute,
                                   stale_min_day=max(st["scan_floor"], st["max_day"] - 14))

        if route == "yanks":
            def validate(b):
                require_fields(b, {"package", "version", "day"}, {"ecosystem"})
                eco = v_ecosystem(b)
                return {"ecosystem": eco, "package": v_package(b["package"]),
                        "version": v_version_eco(eco, b["version"]), "day": v_day(b)}

            def execute(d):
                comp = pkey(d["ecosystem"], d["package"])
                rel = st["releases"].get(comp, {}).get(cid_of(d["ecosystem"], d["version"]))
                if rel is None:
                    return 409, self.error_body("unknown_release")
                if rel["yanked_day"] is not None:
                    return 409, self.error_body("already_yanked")
                rel["yanked_day"] = d["day"]
                self.touch_day(d["day"])
                return 200, {"yank": {"ecosystem": d["ecosystem"],
                                       "package": d["package"],
                                       "version": rel["text"], "day": d["day"]}}
            return self.idempotent(caller, token, path, body, headers, replay, validate, execute)

        if route == "freezes":
            def validate(b):
                require_fields(b, {"deployment_id", "from", "until", "day"})
                day = v_day(b)
                frm = b["from"]
                unt = b["until"]
                did = v_id(b["deployment_id"])
                if not is_int(frm) or frm < 0 or not is_int(unt) or unt < 0:
                    raise e422()
                if frm < day or unt < frm:
                    raise e422()
                return {"deployment_id": did, "from": frm, "until": unt, "day": day}

            def execute(d):
                fdep = st["deployments"].get(d["deployment_id"])
                if fdep is None:
                    return 404, self.error_body("not_found")
                if caller["kind"] == "team" and fdep["team_id"] != caller["team_id"]:
                    return 404, self.error_body("not_found")
                st["freezes"].setdefault(d["deployment_id"], []).append(
                    {"from": d["from"], "until": d["until"], "day": d["day"]})
                self.touch_day(d["day"])
                return 201, {"freeze": {"deployment_id": d["deployment_id"],
                                         "from": d["from"], "until": d["until"],
                                         "day": d["day"]}}
            return self.idempotent(caller, token, path, body, headers, replay, validate, execute)

        if route == "changes":
            def validate(b):
                require_fields(b, {"day"}, {"criticality", "windows"})
                if "criticality" not in b and "windows" not in b:
                    raise e422()
                out = {"day": v_day(b), "criticality": None, "windows": None}
                if "criticality" in b:
                    out["criticality"] = v_criticality(b["criticality"])
                if "windows" in b:
                    out["windows"] = v_windows(b["windows"])
                return out

            def execute(d):
                if d["criticality"] is not None:
                    dep["criticality"] = d["criticality"]
                if d["windows"] is not None:
                    dep["windows"] = list(d["windows"])
                dep["changes"].append({
                    "day": d["day"], "criticality": d["criticality"],
                    "windows": list(d["windows"]) if d["windows"] is not None else None,
                    "seq": self._seq(),
                })
                self.touch_day(d["day"])
                return 200, {"deployment": self.deployment_obj(dep)}
            return self.idempotent(caller, token, path, body, headers, replay, validate, execute)

        if route == "tokens":
            def validate(b):
                require_fields(b, {"day", "token"}, {"role", "team_id"})
                day = v_day(b)
                tok = b["token"]
                if not is_nonempty_str(tok):
                    raise e422()
                has_role = "role" in b
                has_team = "team_id" in b
                if has_role and has_team:
                    # lenient team form: role=team together with team_id
                    if b["role"] == "team":
                        return {"day": day, "token": tok, "target": "team",
                                "team_id": v_id(b["team_id"])}
                    raise e422()
                if has_role:
                    if b["role"] not in ("feed", "scanner"):
                        raise e422()
                    return {"day": day, "token": tok, "target": b["role"], "team_id": None}
                if has_team:
                    return {"day": day, "token": tok, "target": "team",
                            "team_id": v_id(b["team_id"])}
                raise e422()

            def execute(d):
                if d["target"] == "team" and d["team_id"] not in st["teams"]:
                    return 404, self.error_body("not_found")
                if d["token"] in st["ever_tokens"]:
                    return 409, self.error_body("token_taken")
                if d["target"] == "team":
                    st["teams"][d["team_id"]]["token"] = d["token"]
                    token_obj = {"team_id": d["team_id"], "day": d["day"]}
                elif d["target"] == "feed":
                    st["special_tokens"]["feed"] = d["token"]
                    token_obj = {"role": "feed", "day": d["day"]}
                else:
                    st["special_tokens"]["scanner"] = d["token"]
                    token_obj = {"role": "scanner", "day": d["day"]}
                st["ever_tokens"][d["token"]] = 1
                self.touch_day(d["day"])
                return 200, {"token": token_obj}
            return self.idempotent(caller, token, path, body, headers, replay, validate, execute)

        if route == "amendments":
            def validate(b):
                require_fields(b, {"day"}, {"ranges", "severity"})
                if "ranges" not in b and "severity" not in b:
                    raise e422()
                out = {"day": v_day(b), "ranges": None, "severity": None}
                if "ranges" in b:
                    out["ranges"] = v_ranges_eco(b["ranges"], adv["ecosystem"])
                if "severity" in b:
                    sev = b["severity"]
                    if not is_int(sev) or not (0 <= sev <= 100):
                        raise e422()
                    out["severity"] = sev
                return out

            def execute(d):
                if adv["withdrawn_day"] is not None:
                    return 409, self.error_body("withdrawn")
                adv["amendments"].append({
                    "day": d["day"], "seq": self._seq(),
                    "ranges": copy.deepcopy(d["ranges"]) if d["ranges"] is not None else None,
                    "severity": d["severity"],
                })
                adv["amended_day"] = d["day"]
                if d["ranges"] is not None:
                    adv["ranges"] = copy.deepcopy(d["ranges"])
                if d["severity"] is not None:
                    adv["severity"] = d["severity"]
                self.touch_day(d["day"])
                for dep_id in list(st["deployments"].keys()):
                    self._sync_pair(dep_id, adv["advisory_id"])
                return 200, {"advisory": self.advisory_obj(adv)}
            return self.idempotent(caller, token, path, body, headers, replay, validate, execute)

        if route == "withdrawal":
            def validate(b):
                require_fields(b, {"day"})
                return {"day": v_day(b)}

            def execute(d):
                if adv["withdrawn_day"] is not None:
                    return 409, self.error_body("withdrawn")
                adv["withdrawn_day"] = d["day"]
                adv["withdrawn_seq"] = self._seq()
                self.touch_day(d["day"])
                for dep_id in list(st["deployments"].keys()):
                    self._sync_pair(dep_id, adv["advisory_id"])
                return 200, {"advisory": self.advisory_obj(adv)}
            return self.idempotent(caller, token, path, body, headers, replay, validate, execute)

        if route == "acceptances":
            def validate(b):
                require_fields(b, {"deployment_id", "advisory_id", "until", "day"})
                day = v_day(b)
                until = b["until"]
                if not is_int(until) or until < 0 or until < day:
                    raise e422()
                return {"deployment_id": v_id(b["deployment_id"]),
                        "advisory_id": v_id(b["advisory_id"]),
                        "until": until, "day": day}

            def execute(d):
                adep = st["deployments"].get(d["deployment_id"])
                if adep is None:
                    return 404, self.error_body("not_found")
                if caller["kind"] == "team" and adep["team_id"] != caller["team_id"]:
                    return 404, self.error_body("not_found")
                if d["advisory_id"] not in st["exposures"].get(d["deployment_id"], {}):
                    return 409, self.error_body("not_exposed")
                st["acceptances"].append({
                    "deployment_id": d["deployment_id"],
                    "advisory_id": d["advisory_id"],
                    "from": d["day"], "until": d["until"], "seq": self._seq(),
                })
                self.touch_day(d["day"])
                return 201, {"acceptance": {
                    "deployment_id": d["deployment_id"],
                    "advisory_id": d["advisory_id"],
                    "from": d["day"], "until": d["until"],
                }}
            return self.idempotent(caller, token, path, body, headers, replay, validate, execute)

        if route == "plans":
            def validate(b):
                require_fields(b, {"day", "slots"})
                slots = b["slots"]
                if not is_int(slots) or not (0 <= slots <= 1000):
                    raise e422()
                return {"day": v_day(b), "slots": slots}

            def execute(d):
                day_key = str(d["day"])
                if day_key in st["plans"]:
                    return 409, self.error_body("already_planned")
                upgrades = self.compute_plan(d["day"], d["slots"])
                plan = {"day": d["day"], "slots": d["slots"], "upgrades": upgrades}
                st["plans"][day_key] = copy.deepcopy(plan)
                self.touch_day(d["day"])
                return 201, {"plan": plan}
            return self.idempotent(caller, token, path, body, headers, replay, validate, execute)

        raise e404()

    # --------------------------------------------------------------- _test
    def _test(self, method, seg, headers, raw, parsed, replay):
        if seg == ["_test", "reset"] and method == "POST":
            body = self.parse_json_body(raw, parsed)
            fresh = self._state_from_reset(body)
            self.state = fresh
            self._version += 1
            self._clear_asof_caches()
            if not replay:
                self.persist({"type": "replace", "state": copy.deepcopy(fresh)})
            return 204, None
        if seg == ["_test", "export"] and method == "GET":
            state = copy.deepcopy(self.state)
            checksum = hashlib.sha256(canon(state).encode("utf-8")).hexdigest()
            return 200, {"format": EXPORT_FORMAT, "checksum": checksum, "state": state}
        if seg == ["_test", "import"] and method == "POST":
            doc = self._parse_any(raw, parsed)
            state = self._state_from_import(doc)
            self.state = state
            self._version += 1
            self._clear_asof_caches()
            if not replay:
                self.persist({"type": "replace", "state": copy.deepcopy(state)})
            return 204, None
        raise e404()

    def _parse_any(self, raw, parsed):
        if parsed is not _UNSET:
            return parsed
        if raw is None or len(raw) == 0:
            raise e422()
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            raise e422()

    def _state_from_reset(self, body):
        require_fields(body, {"teams", "deployments", "feed_token",
                              "scanner_token", "ops_token"})
        teams_in = body["teams"]
        deps_in = body["deployments"]
        if not isinstance(teams_in, list) or not isinstance(deps_in, list):
            raise e422()
        teams = {}
        tokens_seen = []
        for t in teams_in:
            if not isinstance(t, dict) or set(t.keys()) != {"team_id", "token"}:
                raise e422()
            tid = v_id(t["team_id"])
            if not is_nonempty_str(t["token"]):
                raise e422()
            if tid in teams:
                raise e422()
            teams[tid] = {"team_id": tid, "token": t["token"]}
            tokens_seen.append(t["token"])
        specials = {}
        for role in ("feed", "scanner", "ops"):
            tok = body[role + "_token"]
            if not is_nonempty_str(tok):
                raise e422()
            specials[role] = tok
            tokens_seen.append(tok)
        if len(tokens_seen) != len(set(tokens_seen)):
            raise e422()
        deployments = {}
        for d in deps_in:
            if not isinstance(d, dict) or set(d.keys()) != {
                "deployment_id", "team_id", "criticality", "windows",
            }:
                raise e422()
            did = v_id(d["deployment_id"])
            tid = d["team_id"]
            if not isinstance(tid, str) or ID_RE.match(tid) is None:
                raise e422()
            if tid not in teams:
                raise e422()
            if did in deployments:
                raise e422()
            deployments[did] = {
                "deployment_id": did,
                "team_id": tid,
                "criticality": v_criticality(d["criticality"]),
                "windows": v_windows(d["windows"]),
                "packages": {},
                "last_scan_day": None,
                "changes": [],
                "scan_history": [],
                "base_criticality": v_criticality(d["criticality"]),
                "base_windows": v_windows(d["windows"]),
            }
        fresh = empty_state()
        fresh["teams"] = teams
        fresh["deployments"] = deployments
        fresh["special_tokens"] = specials
        fresh["ever_tokens"] = {tok: 1 for tok in tokens_seen}
        return fresh

    def _state_from_import(self, doc):
        if not isinstance(doc, dict) or set(doc.keys()) != {"format", "checksum", "state"}:
            raise e422()
        state = doc["state"]
        if not isinstance(doc["checksum"], str) or not isinstance(state, dict):
            raise e422()
        digest = hashlib.sha256(canon(state).encode("utf-8")).hexdigest()
        if digest != doc["checksum"]:
            raise e422()
        if doc["format"] == EXPORT_FORMAT:
            validate_state_or_raise(state)
            return copy.deepcopy(state)
        if doc["format"] == EXPORT_FORMAT_V3:
            validate_state_v3_or_raise(state)
            converted = self._convert_v3_to_v4(state)
            validate_state_or_raise(converted)
            return converted
        if doc["format"] == EXPORT_FORMAT_V2:
            validate_state_v2_or_raise(state)
            v3state = self._convert_v2_state(state)
            converted = self._convert_v3_to_v4(v3state)
            validate_state_or_raise(converted)
            return converted
        if doc["format"] == EXPORT_FORMAT_V1:
            validate_state_v1_or_raise(state)
            v2state = self._convert_v1_state(state)
            v3state = self._convert_v2_state(v2state)
            converted = self._convert_v3_to_v4(v3state)
            validate_state_or_raise(converted)
            return converted
        raise e422()

    def _convert_v3_to_v4(self, v3):
        """Stage-3 state -> stage-4 state (no amendments/withdrawals/
        acceptances; floors set to the document's highest day)."""
        st = empty_state()
        st["max_day"] = v3["max_day"]
        st["teams"] = copy.deepcopy(v3["teams"])
        st["special_tokens"] = copy.deepcopy(v3["special_tokens"])
        st["ever_tokens"] = copy.deepcopy(v3["ever_tokens"])
        st["releases"] = copy.deepcopy(v3["releases"])
        st["advisories"] = {}
        for aid, a in v3["advisories"].items():
            na = copy.deepcopy(a)
            na["published_ranges"] = copy.deepcopy(a["ranges"])
            na["published_severity"] = a["severity"]
            na["amendments"] = []
            na["amended_day"] = None
            na["withdrawn_day"] = None
            na["withdrawn_seq"] = None
            na["published_seq"] = -1
            na["exploited_seq"] = -1 if a["exploited_day"] is not None else None
            st["advisories"][aid] = na
        deps = {}
        for did, d in v3["deployments"].items():
            nd = copy.deepcopy(d)
            nd["scan_history"] = [
                {"day": e["day"], "seq": -1, "packages": copy.deepcopy(e["packages"])}
                for e in d["scan_history"]
            ]
            nd["changes"] = [
                {"day": c["day"], "criticality": c["criticality"],
                 "windows": copy.deepcopy(c["windows"]), "seq": -1}
                for c in d["changes"]
            ]
            deps[did] = nd
        st["deployments"] = deps
        st["exposures"] = copy.deepcopy(v3["exposures"])
        hist = {}
        for did, by_adv in v3["exposure_history"].items():
            hist[did] = {}
            for aid, ivs in by_adv.items():
                hist[did][aid] = [
                    {"opened_day": iv["opened_day"], "closed_day": iv["closed_day"]}
                    for iv in ivs
                ]
        st["exposure_history"] = hist
        st["plans"] = copy.deepcopy(v3["plans"])
        st["freezes"] = copy.deepcopy(v3["freezes"])
        st["idempotency"] = copy.deepcopy(v3["idempotency"])
        st["asof_floor"] = v3["asof_floor"]
        st["known_floor"] = v3["max_day"]
        st["scan_floor"] = v3["max_day"]
        st["acceptances"] = []
        st["day_seq_log"] = []
        st["seq_counter"] = 0
        return st

    def _convert_v2_state(self, v2):
        """Stage-2 state -> stage-3 state (releases require nothing,
        history synthesised from current records, as_of floor set)."""
        st = empty_state()
        st["max_day"] = v2["max_day"]
        st["teams"] = copy.deepcopy(v2["teams"])
        st["special_tokens"] = copy.deepcopy(v2["special_tokens"])
        st["ever_tokens"] = copy.deepcopy(v2["ever_tokens"])
        days = [v2["max_day"]]
        releases = {}
        for comp, vers in v2["releases"].items():
            releases[comp] = {}
            for cid, rel in vers.items():
                releases[comp][cid] = {"text": rel["text"], "day": rel["day"],
                                        "yanked_day": rel["yanked_day"], "requires": []}
                days.append(rel["day"])
                if rel["yanked_day"] is not None:
                    days.append(rel["yanked_day"])
        st["releases"] = releases
        st["advisories"] = copy.deepcopy(v2["advisories"])
        for a in st["advisories"].values():
            days.append(a["published_day"])
            if a["exploited_day"] is not None:
                days.append(a["exploited_day"])
        deps = {}
        for did, d in v2["deployments"].items():
            nd = copy.deepcopy(d)
            nd["base_criticality"] = d["criticality"]
            nd["base_windows"] = list(d["windows"])
            if d["last_scan_day"] is not None:
                nd["scan_history"] = [{"day": d["last_scan_day"],
                                        "packages": copy.deepcopy(d["packages"])}]
                days.append(d["last_scan_day"])
            else:
                nd["scan_history"] = []
            for ch in d["changes"]:
                days.append(ch["day"])
            deps[did] = nd
        st["deployments"] = deps
        st["exposures"] = copy.deepcopy(v2["exposures"])
        hist = {}
        for did, by_adv in v2["exposures"].items():
            hist[did] = {}
            for aid, e in by_adv.items():
                hist[did][aid] = [{"opened_day": e["opened_day"],
                                   "fix_by": e["fix_by"], "closed_day": None}]
        st["exposure_history"] = hist
        st["plans"] = copy.deepcopy(v2["plans"])
        for p in st["plans"].values():
            days.append(p["day"])
        st["freezes"] = copy.deepcopy(v2["freezes"])
        for lst in st["freezes"].values():
            for f in lst:
                days.append(f["day"])
        st["idempotency"] = copy.deepcopy(v2["idempotency"])
        st["asof_floor"] = max(days) if days else 0
        return st

    def _convert_v1_state(self, v1):
        """Stage-1 state -> stage-2 state (every package plain)."""
        st = empty_state()
        st["max_day"] = v1["max_day"]
        st["teams"] = copy.deepcopy(v1["teams"])
        st["special_tokens"] = copy.deepcopy(v1["special_tokens"])
        st["ever_tokens"] = copy.deepcopy(v1["ever_tokens"])
        releases = {}
        for pkg, vers in v1["releases"].items():
            comp = pkey("plain", pkg)
            releases[comp] = {
                cid_of("plain", ver): {"text": ver, "day": d, "yanked_day": None}
                for ver, d in vers.items()
            }
        st["releases"] = releases
        st["advisories"] = {}
        for aid, a in v1["advisories"].items():
            na = copy.deepcopy(a)
            na["ecosystem"] = "plain"
            st["advisories"][aid] = na
        deps = {}
        for did, d in v1["deployments"].items():
            nd = copy.deepcopy(d)
            nd["packages"] = {pkey("plain", p): v for p, v in d["packages"].items()}
            deps[did] = nd
        st["deployments"] = deps
        exposures = {}
        for did, by_adv in v1["exposures"].items():
            exposures[did] = {}
            for aid, e in by_adv.items():
                ne = copy.deepcopy(e)
                ne["ecosystem"] = "plain"
                exposures[did][aid] = ne
        st["exposures"] = exposures
        plans = {}
        for day_key, p in v1["plans"].items():
            np = copy.deepcopy(p)
            np["upgrades"] = [
                {"deployment_id": u["deployment_id"], "ecosystem": "plain",
                 "package": u["package"], "version": u["version"]}
                for u in p["upgrades"]
            ]
            plans[day_key] = np
        st["plans"] = plans
        # idempotency records preserved verbatim (stage-1 response shapes
        # are repeated exactly on replay)
        st["idempotency"] = copy.deepcopy(v1["idempotency"])
        st["freezes"] = {}
        return st

    # ------------------------------------------------------------ summary
    def _summary(self, as_of=None, known=None, cutoff=None):
        if as_of is not None:
            if known is not None:
                ckey = (as_of, known, cutoff if cutoff is not None else -2)
                if ckey in self._known_summary_cache:
                    return dict(self._known_summary_cache[ckey])
                rows = self._historical_rows_cached(as_of, known, cutoff)
                crit_cache = {}
                risk = 0
                overdue = 0
                exploited_open = 0
                for dep_id, aid, row, adv, fix_by, dep in rows:
                    if dep_id not in crit_cache:
                        crit_cache[dep_id] = self._crit_windows_at(dep, as_of, cutoff)[0]
                    if row["overdue"]:
                        overdue += 1
                    if row["exploited"]:
                        exploited_open += 1
                    if row["accepted_until"] is None:
                        _at = self._adv_at(adv, (as_of, 10 ** 18, 10 ** 18), cutoff)
                        _sev = _at[1] if _at is not None else adv["published_severity"]
                        risk += self.weight_on(crit_cache[dep_id], _sev,
                                               adv["exploited_day"] if (adv["exploited_seq"] is not None and (cutoff is None or adv["exploited_seq"] < cutoff)) else None,
                                               fix_by, as_of)
                result = {"day": as_of, "open_exposures": len(rows), "overdue": overdue,
                          "exploited_open": exploited_open, "risk": risk}
                if len(self._known_summary_cache) >= 32:
                    self._known_summary_cache.clear()
                self._known_summary_cache[ckey] = result
                return dict(result)
            if as_of in self._asof_summary_perm:
                return dict(self._asof_summary_perm[as_of])
            skey = (self._version, as_of)
            if as_of >= self.max_day() and skey in self._asof_summary_frontier:
                return dict(self._asof_summary_frontier[skey])
            rows = self._historical_rows_cached(as_of)
            crit_cache = {}
            risk = 0
            overdue = 0
            exploited_open = 0
            for dep_id, aid, row, adv, fix_by, dep in rows:
                if dep_id not in crit_cache:
                    crit_cache[dep_id] = self._crit_windows_at(dep, as_of)[0]
                if row["overdue"]:
                    overdue += 1
                if row["exploited"]:
                    exploited_open += 1
                if row["accepted_until"] is None:
                    _at = self._adv_at(adv, (as_of, 10 ** 18, 10 ** 18), None)
                    _sev = _at[1] if _at is not None else adv["published_severity"]
                    risk += self.weight_on(crit_cache[dep_id], _sev,
                                           adv["exploited_day"], fix_by, as_of)
            result = {"day": as_of, "open_exposures": len(rows), "overdue": overdue,
                      "exploited_open": exploited_open, "risk": risk}
            if as_of < self.max_day():
                if len(self._asof_summary_perm) >= 32:
                    self._asof_summary_perm.clear()
                self._asof_summary_perm[as_of] = result
            else:
                self._asof_summary_frontier.clear()
                self._asof_summary_frontier[skey] = result
            return dict(result)
        day = self.max_day()
        cache_key = (self._version, day)
        if self._summary_cache is not None and self._summary_cache[0] == cache_key:
            return dict(self._summary_cache[1])
        st = self.state
        acc_map = self._accepted_map(day, None)
        open_count = 0
        overdue = 0
        exploited_open = 0
        risk = 0
        for dep_id, by_adv in st["exposures"].items():
            dep = st["deployments"][dep_id]
            for aid, exp in by_adv.items():
                adv = st["advisories"][aid]
                open_count += 1
                fix_by = exp["opened_day"] + fix_by_delta(adv["severity"])
                is_acc = (dep_id, aid) in acc_map
                if not is_acc and day > fix_by:
                    overdue += 1
                if adv["exploited_day"] is not None:
                    exploited_open += 1
                if not is_acc:
                    risk += self.weight_on(dep["criticality"], adv["severity"],
                                           adv["exploited_day"], fix_by, day)
        result = {
            "day": day,
            "open_exposures": open_count,
            "overdue": overdue,
            "exploited_open": exploited_open,
            "risk": risk,
        }
        self._summary_cache = (cache_key, result)
        return dict(result)

    def _exposures(self, caller, query):
        st = self.state
        dep_filter = None
        if "deployment_id" in query and query["deployment_id"]:
            dep_filter = query["deployment_id"][0]
            dep = st["deployments"].get(dep_filter)
            if dep is None:
                raise e404()
            if caller["kind"] == "team" and dep["team_id"] != caller["team_id"]:
                raise e404()
        limit = 100
        if "limit" in query and query["limit"]:
            raw_limit = query["limit"][0]
            if re.match(r"^-?[0-9]+$", raw_limit) is None:
                raise e422()
            limit = int(raw_limit)
            if not (1 <= limit <= 500):
                raise e422()
        eco_filter = None
        if "ecosystem" in query and query["ecosystem"]:
            eco_filter = query["ecosystem"][0]
            if eco_filter not in ECOSYSTEMS:
                raise e422()
        after = None
        if "after" in query and query["after"]:
            raw_after = query["after"][0]
            parts = raw_after.split("/")
            if len(parts) != 2 or ID_RE.match(parts[0]) is None or ID_RE.match(parts[1]) is None:
                raise e422()
            after = (parts[0], parts[1])
        as_of = self._parse_as_of(query)
        known_val, known_cutoff = self._parse_known(query, as_of)
        if as_of is not None:
            page = []
            has_more = False
            for dep_id, aid, row, adv, fix_by, dep in self._historical_rows_cached(as_of, known_val, known_cutoff):
                if caller["kind"] == "team" and dep["team_id"] != caller["team_id"]:
                    continue
                if dep_filter is not None and dep_id != dep_filter:
                    continue
                if eco_filter is not None and row["ecosystem"] != eco_filter:
                    continue
                if after is not None and not ((dep_id, aid) > after):
                    continue
                if len(page) >= limit:
                    has_more = True
                    break
                page.append(row)
            return {"exposures": page, "has_more": has_more}
        page = []
        has_more = False
        via_cache = {}
        if dep_filter is not None:
            dep_ids = [dep_filter] if dep_filter in st["exposures"] else []
        else:
            dep_ids = sorted(st["exposures"].keys())
        for dep_id in dep_ids:
            if after is not None and dep_id < after[0]:
                continue
            dep = st["deployments"][dep_id]
            if caller["kind"] == "team" and dep["team_id"] != caller["team_id"]:
                continue
            by_adv = st["exposures"][dep_id]
            for aid in sorted(by_adv.keys()):
                if eco_filter is not None and by_adv[aid]["ecosystem"] != eco_filter:
                    continue
                if after is not None and not ((dep_id, aid) > after):
                    continue
                if len(page) >= limit:
                    has_more = True
                    break
                _exp = by_adv[aid]
                _comp = pkey(_exp["ecosystem"], _exp["package"])
                _vk = (dep_id, _comp)
                if _vk not in via_cache:
                    via_cache[_vk] = self.via_for(dep["packages"], _comp)
                page.append(self.exposure_obj(_exp, st["advisories"][aid], via_cache[_vk]))
            if has_more:
                break
        return {"exposures": page, "has_more": has_more}

    # --------------------------------------------------------------- plans
    def compute_plan(self, day, slots):
        plan_deadline = time.monotonic() + 0.75
        st = self.state
        if slots == 0:
            return []
        frozen = set()
        for dep_id, lst in st["freezes"].items():
            for f in lst:
                if f["from"] <= day <= f["until"]:
                    frozen.add(dep_id)
                    break
        # released versions per ecosystem:package, sorted by ecosystem order
        rel_sorted = {}
        for comp, vers in st["releases"].items():
            eco, pkg = split_pkey(comp)
            entries = []
            for cid, rel in vers.items():
                entries.append({"cid": cid, "text": rel["text"],
                                "key": ver_key(eco, rel["text"]),
                                "yanked_day": rel["yanked_day"],
                                "requires": rel.get("requires", [])})
            entries.sort(key=lambda e: e["key"])
            rel_sorted[comp] = {"entries": entries,
                                "keys": [e["key"] for e in entries]}
        adv_by_comp = {}
        for adv in st["advisories"].values():
            if adv["published_day"] > day or adv.get("withdrawn_day") is not None:
                continue
            adv_by_comp.setdefault(pkey(adv["ecosystem"], adv["package"]), []).append(adv)
        pkg_adv_info = {}

        def adv_info(comp):
            if comp in pkg_adv_info:
                return pkg_adv_info[comp]
            out = []
            entry = rel_sorted.get(comp)
            if entry is not None:
                eco, pkg = split_pkey(comp)
                keys = entry["keys"]
                n = len(keys)
                for adv in adv_by_comp.get(comp, []):
                    intervals = []
                    for r in adv["ranges"]:
                        ilo = bisect.bisect_left(keys, ver_key(eco, r["introduced"])) \
                            if r["introduced"] is not None else 0
                        ihi = bisect.bisect_left(keys, ver_key(eco, r["fixed"])) \
                            if r["fixed"] is not None else n
                        ilo = max(ilo, 0)
                        ihi = min(ihi, n)
                        if ilo < ihi:
                            intervals.append((ilo, ihi))
                    intervals.sort()
                    merged = []
                    for ilo, ihi in intervals:
                        if merged and ilo <= merged[-1][1]:
                            if ihi > merged[-1][1]:
                                merged[-1] = (merged[-1][0], ihi)
                        else:
                            merged.append((ilo, ihi))
                    out.append((adv, merged))
            pkg_adv_info[comp] = out
            return out

        def model_open(dep, comp, cur_ver):
            eco, pkg = split_pkey(comp)
            curt = ver_key(eco, cur_ver)
            stored = st["exposures"].get(dep["deployment_id"], {})
            out = []
            for adv, merged in adv_info(comp):
                if self._accepted_until(dep["deployment_id"], adv["advisory_id"], day, None) is not None:
                    continue
                if any(range_contains_eco(eco, curt, r) for r in adv["ranges"]):
                    exp = stored.get(adv["advisory_id"])
                    if exp is not None:
                        fix_by = exp["fix_by"]
                    else:
                        opened = adv["published_day"]
                        if dep["last_scan_day"] is not None:
                            opened = max(opened, dep["last_scan_day"])
                        fix_by = opened + fix_by_delta(adv["severity"])
                    out.append((adv, merged, fix_by))
            return out

        def closing_candidate(comp, ci, open_list, dep):
            """(text, cid) of a non-yanked release >ci closing the
            highest-today-weight closable model-open advisory, or None."""
            entry = rel_sorted[comp]
            entries = entry["entries"]
            eco, pkg = split_pkey(comp)
            ranked = sorted(
                open_list,
                key=lambda t: -self.weight_on(dep["criticality"], t[0]["severity"],
                                              t[0]["exploited_day"], t[2], day),
            )
            for adv, merged, fix_by in ranked:
                for idx in range(ci + 1, len(entries)):
                    if entries[idx]["yanked_day"] is not None:
                        continue
                    if any(pkey(eco, rq["package"]) not in dep["packages"]
                           for rq in entries[idx].get("requires", [])):
                        continue
                    if any(ilo <= idx < ihi for ilo, ihi in merged):
                        continue
                    return entries[idx]["text"], entries[idx]["cid"]
            return None

        def gen_candidates(dep, comp, ci, entry, open_list, horizon):
            entries = entry["entries"]
            keys = entry["keys"]
            n = len(entries)
            eco, _pkg = split_pkey(comp)
            diff_val = [0] * (n + 2)
            diff_cnt = [0] * (n + 2)
            for adv, merged, fix_by in open_list:
                w = 0
                for t in range(day, day + horizon):
                    if self._accepted_until(dep["deployment_id"], adv["advisory_id"], t, None) is not None:
                        continue
                    w += self.weight_on(dep["criticality"], adv["severity"],
                                        adv["exploited_day"], fix_by, t)
                cur = ci + 1
                for ilo, ihi in merged:
                    if ihi <= cur:
                        continue
                    if ilo > cur:
                        r_end = min(ilo, n)
                        diff_val[cur] += w
                        diff_val[r_end] -= w
                        diff_cnt[cur] += 1
                        diff_cnt[r_end] -= 1
                    cur = max(cur, ihi)
                    if cur >= n:
                        break
                if cur < n:
                    diff_val[cur] += w
                    diff_val[n] -= w
                    diff_cnt[cur] += 1
                    diff_cnt[n] -= 1
            candidates = []
            run_val = 0
            run_cnt = 0
            for j in range(n):
                run_val += diff_val[j]
                run_cnt += diff_cnt[j]
                if j <= ci:
                    continue
                if entries[j]["yanked_day"] is not None:
                    continue
                if any(pkey(eco, rq["package"]) not in dep["packages"]
                       for rq in entries[j]["requires"]):
                    continue
                if run_cnt > 0:
                    candidates.append({"idx": j, "cid": entries[j]["cid"],
                                       "text": entries[j]["text"],
                                       "value": run_val, "count": run_cnt})
            return candidates

        groups = []
        model_cache = {}
        for dep in st["deployments"].values():
            if (day % 7) not in dep["windows"]:
                continue
            dep_id = dep["deployment_id"]
            if dep_id in frozen:
                continue
            horizon = 1
            while horizon <= 7 and ((day + horizon) % 7) not in dep["windows"]:
                horizon += 1
            if horizon > 7:
                horizon = 7
            for comp, cur_ver in dep["packages"].items():
                eco, pkg = split_pkey(comp)
                entry = rel_sorted.get(comp)
                if entry is None:
                    continue
                entries = entry["entries"]
                keys = entry["keys"]
                n = len(entries)
                curt = ver_key(eco, cur_ver)
                ci = bisect.bisect_left(keys, curt)
                if ci >= n or keys[ci] != curt or ci + 1 >= n:
                    continue
                open_list = model_open(dep, comp, cur_ver)
                if not open_list:
                    continue
                model_cache[(dep_id, comp)] = (dep, cur_ver, ci, open_list)
                candidates = gen_candidates(dep, comp, ci, entry, open_list, horizon)
                if not candidates:
                    continue
                best = max(candidates, key=lambda c: (c["value"], c["count"], -c["idx"]))
                groups.append({
                    "deployment_id": dep_id, "ecosystem": eco, "package": pkg,
                    "comp": comp,
                    "candidates": candidates if eco != "plain" else [best],
                    "best": (best["value"], best["count"]), "best_cand": best,
                })

        def slot_key_for(gidx, g, cand):
            if g["ecosystem"] == "plain":
                return ("plain", gidx, cand["cid"])
            return (g["ecosystem"], g["package"], cand["cid"])

        # --- selection ---
        # Plain groups: each upgrade is its own slot, so plain selection is
        # simply groups in decreasing best-candidate value order.
        # Non-plain groups: slot items shared across deployments, selected
        # by lazy greedy over marginal value (only groups for which the
        # item's candidate is their best candidate count towards marginal).
        plain_order = [gi for gi, g in enumerate(groups) if g["ecosystem"] == "plain"]
        plain_order.sort(key=lambda gi: (-groups[gi]["best"][0], -groups[gi]["best"][1],
                                         groups[gi]["deployment_id"], groups[gi]["package"]))
        plain_ptr = 0
        items = {}
        for gidx, g in enumerate(groups):
            if g["ecosystem"] == "plain":
                continue
            for cand in g["candidates"]:
                sk = slot_key_for(gidx, g, cand)
                item = items.get(sk)
                if item is None:
                    item = {"key": sk, "text": cand["text"], "cid": cand["cid"],
                            "entries": [], "total_value": 0, "total_count": 0}
                    items[sk] = item
                item["entries"].append((gidx, cand["value"], cand["count"]))
                item["total_value"] += cand["value"]
                item["total_count"] += cand["count"]
        heap = [(-it["total_value"], -it["total_count"], str(sk), sk)
                for sk, it in items.items()]
        heapq.heapify(heap)
        assigned = {}
        used_slots = set()
        dep_assign = {}

        def rule3_ok(dep_id, add_map, base=None):
            dep = st["deployments"][dep_id]
            merged = dict(dep_assign.get(dep_id, {}) if base is None else base)
            merged.update(add_map)
            if not merged:
                return True
            runs = dict(dep["packages"])
            runs.update(merged)
            upgraded = set(merged.keys())
            for comp in upgraded:
                if comp not in runs:
                    return False
                for rcomp, rng in self.requires_of(comp, runs[comp]):
                    reco, _rp = split_pkey(rcomp)
                    if rcomp not in runs or not range_contains_eco(
                            reco, ver_key(reco, runs[rcomp]), rng):
                        return False
            for comp, ver in runs.items():
                for rcomp, rng in self.requires_of(comp, ver):
                    if rcomp in upgraded:
                        reco, _rp = split_pkey(rcomp)
                        if rcomp not in runs or not range_contains_eco(
                                reco, ver_key(reco, runs[rcomp]), rng):
                            return False
            return True

        def register(gidx, cand, sk):
            g = groups[gidx]
            if not rule3_ok(g["deployment_id"], {g["comp"]: cand["text"]}):
                return False
            used_slots.add(sk)
            dep_assign.setdefault(g["deployment_id"], {})[g["comp"]] = cand["text"]
            assigned[gidx] = {
                "deployment_id": g["deployment_id"], "ecosystem": g["ecosystem"],
                "package": g["package"], "comp": g["comp"],
                "version": cand["text"], "cid": cand["cid"],
                "slot_key": sk, "value": cand["value"], "count": cand["count"],
                "gidx": gidx,
            }
            return True

        def marginal(item):
            tv = 0
            tc = 0
            for gidx, val, cnt in item["entries"]:
                if gidx not in assigned and (val, cnt) == groups[gidx]["best"]:
                    tv += val
                    tc += cnt
            return tv, tc

        def confirm_nonplain_top():
            while heap:
                negv, negc, _s, sk = heapq.heappop(heap)
                if sk in used_slots:
                    continue
                item = items[sk]
                mv, mc = marginal(item)
                if heap and -heap[0][0] > mv:
                    heapq.heappush(heap, (-mv, -mc, str(sk), sk))
                    continue
                return mv, mc, item
            return None

        def select_plain(gidx):
            g = groups[gidx]
            cand = g["best_cand"]
            register(gidx, cand, slot_key_for(gidx, g, cand))

        def select_nonplain(item):
            sk = item["key"]
            used_slots.add(sk)
            for gidx, val, cnt in item["entries"]:
                if gidx in assigned:
                    continue
                g = groups[gidx]
                if (val, cnt) != g["best"]:
                    continue
                register(gidx, {"text": item["text"], "cid": item["cid"],
                                "value": val, "count": cnt}, sk)

        while len(used_slots) < slots:
            plain_gidx = plain_order[plain_ptr] if plain_ptr < len(plain_order) else None
            plain_best = groups[plain_gidx]["best"] if plain_gidx is not None else None
            top = confirm_nonplain_top()
            if plain_gidx is None and top is None:
                break
            if top is None:
                select_plain(plain_gidx)
                plain_ptr += 1
                continue
            mv, mc, item = top
            if plain_gidx is None:
                if mv == 0:
                    heapq.heappush(heap, (-mv, -mc, str(item["key"]), item["key"]))
                    break
                select_nonplain(item)
                continue
            if plain_best >= (mv, mc):
                heapq.heappush(heap, (-mv, -mc, str(item["key"]), item["key"]))
                select_plain(plain_gidx)
                plain_ptr += 1
            else:
                select_nonplain(item)

        # verify chosen upgrades really close a model-open exposure and
        # keep the deployment's set rule-3 valid
        final = []
        used = set()
        kept_assign = {}
        for gidx, a in assigned.items():
            dep, cur_ver, ci, open_list = model_cache[(a["deployment_id"], a["comp"])]
            eco = a["ecosystem"]
            vt = ver_key(eco, a["version"])
            closes = any(
                not any(range_contains_eco(eco, vt, r) for r in adv["ranges"])
                for adv, merged, fix_by in open_list
            )
            base = kept_assign.get(a["deployment_id"], {})
            if closes and rule3_ok(a["deployment_id"], {a["comp"]: a["version"]}, base=base):
                final.append(a)
                used.add(a["slot_key"])
                kept_assign.setdefault(a["deployment_id"], {})[a["comp"]] = a["version"]
            else:
                repl = closing_candidate(a["comp"], ci, open_list, dep)
                if repl is not None:
                    text, cid = repl
                    if rule3_ok(a["deployment_id"], {a["comp"]: text}, base=base):
                        g = groups[gidx]
                        sk = slot_key_for(gidx, g, {"cid": cid})
                        na = dict(a)
                        na["version"] = text
                        na["cid"] = cid
                        na["slot_key"] = sk
                        final.append(na)
                        used.add(sk)
                        kept_assign.setdefault(a["deployment_id"], {})[a["comp"]] = text
        dep_assign = kept_assign
        assigned_keys = {(a["deployment_id"], a["comp"]) for a in final}

        # fill: zero-cost (already-used slot) assignments first, then spend
        # remaining slots on the best remaining group, repeat.
        while True:
            progress = False
            zero = []
            for gidx, g in enumerate(groups):
                key = (g["deployment_id"], g["comp"])
                if key in assigned_keys:
                    continue
                cands = [c for c in g["candidates"]
                         if slot_key_for(gidx, g, c) in used]
                if cands:
                    cands.sort(key=lambda c: (-c["value"], -c["count"], c["idx"]))
                    chosen_c = None
                    for _c in cands:
                        if rule3_ok(g["deployment_id"], {g["comp"]: _c["text"]}):
                            chosen_c = _c
                            break
                    if chosen_c is not None:
                        zero.append((gidx, g, chosen_c))
            zero.sort(key=lambda t: (-t[2]["value"], -t[2]["count"],
                                     t[1]["deployment_id"], t[1]["package"]))
            for gidx, g, cand in zero:
                final.append({
                    "deployment_id": g["deployment_id"], "ecosystem": g["ecosystem"],
                    "package": g["package"], "comp": g["comp"],
                    "version": cand["text"], "cid": cand["cid"],
                    "slot_key": slot_key_for(gidx, g, cand),
                    "value": cand["value"], "count": cand["count"],
                })
                assigned_keys.add((g["deployment_id"], g["comp"]))
                dep_assign.setdefault(g["deployment_id"], {})[g["comp"]] = cand["text"]
                progress = True
            if len(used) >= slots:
                break
            options = []
            for gidx, g in enumerate(groups):
                key = (g["deployment_id"], g["comp"])
                if key in assigned_keys:
                    continue
                cands = sorted(g["candidates"],
                               key=lambda c: (-c["value"], -c["count"], c["idx"]))
                chosen_c = None
                for _c in cands:
                    if rule3_ok(g["deployment_id"], {g["comp"]: _c["text"]}):
                        chosen_c = _c
                        break
                if chosen_c is not None:
                    options.append((gidx, g, chosen_c))
            if not options:
                break
            options.sort(key=lambda t: (-t[2]["value"], -t[2]["count"],
                                        t[1]["deployment_id"], t[1]["package"]))
            gidx, g, cand = options[0]
            sk = slot_key_for(gidx, g, cand)
            final.append({
                "deployment_id": g["deployment_id"], "ecosystem": g["ecosystem"],
                "package": g["package"], "comp": g["comp"],
                "version": cand["text"], "cid": cand["cid"],
                "slot_key": sk, "value": cand["value"], "count": cand["count"],
            })
            assigned_keys.add((g["deployment_id"], g["comp"]))
            dep_assign.setdefault(g["deployment_id"], {})[g["comp"]] = cand["text"]
            used.add(sk)
            progress = True
            if not progress:
                break
        # --- set repair (rule 4): add rule-3-valid closing sets ---
        class _SearchTimeout(Exception):
            pass

        def _slot_id(dep_id, comp, text):
            eco, _pkg = split_pkey(comp)
            if eco == "plain":
                return ("plain", dep_id, comp)
            return (eco, _pkg, cid_of(eco, text))

        _cand_cache = {}

        def _candidates_for(dep, comp):
            _ck = (dep["deployment_id"], comp)
            if _ck in _cand_cache:
                return _cand_cache[_ck]
            eco, _pkg = split_pkey(comp)
            entry = rel_sorted.get(comp)
            if entry is None or comp not in dep["packages"]:
                _cand_cache[_ck] = []
                return []
            curt = ver_key(eco, dep["packages"][comp])
            _res = [e for e in entry["entries"]
                    if e["key"] > curt and e["yanked_day"] is None
                    and all(pkey(eco, rq["package"]) in dep["packages"]
                            for rq in e["requires"])]
            _cand_cache[_ck] = _res
            return _res

        def _find_set(dep, target_comp, target_adv, max_cost, used_ids):
            dep_id = dep["deployment_id"]
            eco_t, _p = split_pkey(target_comp)
            existing = dict(dep_assign.get(dep_id, {}))
            cand_cache = {}

            def cands_of(comp):
                if comp not in cand_cache:
                    cand_cache[comp] = _candidates_for(dep, comp)
                return cand_cache[comp]

            def applied(S):
                runs = dict(dep["packages"])
                runs.update(existing)
                runs.update(S)
                return runs

            def violations(S):
                runs = applied(S)
                upgraded = set(existing) | set(S)
                out = []
                for comp in upgraded:
                    for rcomp, rng in self.requires_of(comp, runs[comp]):
                        reco, _rp = split_pkey(rcomp)
                        if rcomp not in runs or not range_contains_eco(
                                reco, ver_key(reco, runs[rcomp]), rng):
                            out.append((comp, rcomp, rng))
                for comp, ver in runs.items():
                    for rcomp, rng in self.requires_of(comp, ver):
                        if rcomp in upgraded:
                            reco, _rp = split_pkey(rcomp)
                            if rcomp not in runs or not range_contains_eco(
                                    reco, ver_key(reco, runs[rcomp]), rng):
                                out.append((comp, rcomp, rng))
                return out

            def closes_target(S):
                runs = applied(S)
                v = runs.get(target_comp)
                return v is not None and not any(
                    range_contains_eco(eco_t, ver_key(eco_t, v), r)
                    for r in target_adv["ranges"])

            def slot_cost(S):
                return len({_slot_id(dep_id, c, t) for c, t in S.items()} - used_ids)

            def fix_options(S, rq, td, rng, runs):
                opts = []
                eco_td, _tp = split_pkey(td)
                if td not in existing and td in dep["packages"]:
                    cur = S.get(td, dep["packages"][td])
                    for e in cands_of(td):
                        if e["text"] == cur:
                            continue
                        if range_contains_eco(eco_td, e["key"], rng):
                            S2 = dict(S)
                            S2[td] = e["text"]
                            opts.append(S2)
                if rq not in existing and rq in dep["packages"]:
                    cur_r = S.get(rq, dep["packages"][rq])
                    td_text = runs.get(td)
                    for e in cands_of(rq):
                        if e["text"] == cur_r:
                            continue
                        ok = True
                        for rcomp2, rng2 in self.requires_of(rq, e["text"]):
                            if rcomp2 == td:
                                if td_text is None or not range_contains_eco(
                                        eco_td, ver_key(eco_td, td_text), rng2):
                                    ok = False
                                break
                        if ok:
                            S2 = dict(S)
                            S2[rq] = e["text"]
                            opts.append(S2)
                return opts

            nodes = [0]
            visited = set()

            def dfs(S, limit):
                nodes[0] += 1
                if nodes[0] % 256 == 0 and time.monotonic() > plan_deadline:
                    raise _SearchTimeout()
                key = frozenset(S.items())
                if key in visited:
                    return None
                visited.add(key)
                if S and closes_target(S) and not violations(S):
                    return dict(S)
                if len(S) >= limit or slot_cost(S) > max_cost:
                    return None
                viols = violations(S)
                runs = applied(S)
                if not viols:
                    if target_comp in existing or target_comp in S:
                        return None
                    for e in cands_of(target_comp):
                        if any(range_contains_eco(eco_t, e["key"], r)
                               for r in target_adv["ranges"]):
                            continue
                        S2 = dict(S)
                        S2[target_comp] = e["text"]
                        if slot_cost(S2) > max_cost:
                            continue
                        r = dfs(S2, limit)
                        if r is not None:
                            return r
                    return None
                best = None
                for (rq, td, rng) in viols:
                    opts = fix_options(S, rq, td, rng, runs)
                    if not opts:
                        return None
                    if best is None or len(opts) < len(best):
                        best = opts
                for S2 in best:
                    if slot_cost(S2) > max_cost:
                        continue
                    r = dfs(S2, limit)
                    if r is not None:
                        return r
                return None

            max_size = len([c for c in dep["packages"] if c not in existing])
            for limit in range(1, max_size + 1):
                visited = set()
                r = dfs({}, limit)
                if r is not None:
                    return r
            return None

        while time.monotonic() < plan_deadline:
            used_ids = {_slot_id(a["deployment_id"], a["comp"], a["version"]) for a in final}
            remaining = slots - len(used_ids)
            targets = []
            for (dep_id, comp), (dep, cur_ver, ci, open_list) in model_cache.items():
                eco, _pkg = split_pkey(comp)
                applied_ver = dep_assign.get(dep_id, {}).get(comp, cur_ver)
                for adv, merged, fix_by in open_list:
                    if any(range_contains_eco(eco, ver_key(eco, applied_ver), r)
                           for r in adv["ranges"]):
                        w = self.weight_on(dep["criticality"], adv["severity"],
                                           adv["exploited_day"], fix_by, day)
                        targets.append((-w, dep_id, comp, adv))
            targets.sort(key=lambda t: (t[0], t[1], t[3]["advisory_id"]))
            if not targets:
                break
            found = None
            timed_out = False
            for _negw, dep_id, comp, adv in targets:
                if comp in dep_assign.get(dep_id, {}):
                    continue
                if remaining == 0 and split_pkey(comp)[0] == "plain":
                    continue
                dep = st["deployments"][dep_id]
                try:
                    S = _find_set(dep, comp, adv, remaining, used_ids)
                except _SearchTimeout:
                    timed_out = True
                    break
                if S:
                    found = (dep_id, S)
                    break
            if timed_out or found is None:
                break
            dep_id, S = found
            for comp, text in S.items():
                eco, pkg = split_pkey(comp)
                final.append({
                    "deployment_id": dep_id, "ecosystem": eco, "package": pkg,
                    "comp": comp, "version": text, "cid": cid_of(eco, text),
                    "slot_key": _slot_id(dep_id, comp, text), "value": 0, "count": 1,
                })
                dep_assign.setdefault(dep_id, {})[comp] = text
                assigned_keys.add((dep_id, comp))

        return [
            {"deployment_id": a["deployment_id"], "ecosystem": a["ecosystem"],
             "package": a["package"], "version": a["version"]}
            for a in final
        ]
