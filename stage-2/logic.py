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
import json
import re
import sys
import traceback

PKG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
VER_RE = re.compile(
    r"^(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})$"
)
EXPORT_FORMAT = "exposure-stage1-v1"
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


def validate_state_or_raise(st):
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


# ------------------------------------------------------------------- service
class Service:
    def __init__(self, state=None, persist=None):
        self.state = state if state is not None else empty_state()
        self.persist = persist if persist is not None else (lambda event: None)
        self._version = 0
        self._summary_cache = None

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
        return {
            "deployment_id": dep["deployment_id"],
            "team_id": dep["team_id"],
            "criticality": dep["criticality"],
            "windows": list(dep["windows"]),
            "packages": [
                {"package": p, "version": dep["packages"][p]}
                for p in sorted(dep["packages"].keys())
            ],
            "last_scan_day": dep["last_scan_day"],
        }

    @staticmethod
    def advisory_obj(adv):
        return {
            "advisory_id": adv["advisory_id"],
            "package": adv["package"],
            "ranges": copy.deepcopy(adv["ranges"]),
            "severity": adv["severity"],
            "likelihood": adv["likelihood"],
            "published_day": adv["published_day"],
            "exploited_day": adv["exploited_day"],
        }

    def error_body(self, code):
        return {"error": {"code": code, "message": code}}

    def recompute_deployment(self, dep_id, event_day):
        st = self.state
        dep = st["deployments"][dep_id]
        open_map = st["exposures"].setdefault(dep_id, {})
        # close exposures that no longer hold
        for aid in list(open_map.keys()):
            adv = st["advisories"].get(aid)
            ver = dep["packages"].get(adv["package"]) if adv else None
            if adv is None or ver is None or not any(
                range_contains(parse_ver(ver), r) for r in adv["ranges"]
            ):
                del open_map[aid]
        # open new / update version of continuing
        for aid, adv in st["advisories"].items():
            ver = dep["packages"].get(adv["package"])
            if ver is None:
                continue
            if any(range_contains(parse_ver(ver), r) for r in adv["ranges"]):
                if aid in open_map:
                    open_map[aid]["version"] = ver
                else:
                    open_map[aid] = {
                        "deployment_id": dep_id,
                        "advisory_id": aid,
                        "package": adv["package"],
                        "version": ver,
                        "opened_day": event_day,
                        "fix_by": event_day + fix_by_delta(adv["severity"]),
                    }
        if not open_map:
            st["exposures"].pop(dep_id, None)

    def exposure_obj(self, exp, adv):
        return {
            "deployment_id": exp["deployment_id"],
            "advisory_id": exp["advisory_id"],
            "package": exp["package"],
            "version": exp["version"],
            "opened_day": exp["opened_day"],
            "fix_by": exp["fix_by"],
            "exploited": adv["exploited_day"] is not None,
            "overdue": self.max_day() > exp["fix_by"],
        }

    @staticmethod
    def weight_on(criticality, severity, exploited_day, fix_by, day):
        w = criticality * severity
        if exploited_day is not None and exploited_day <= day:
            w *= 10
        if day > fix_by:
            w *= 5
        return w

    # ----------------------------------------------------- idempotent flow
    def idempotent(self, caller, token, path, body, headers, replay,
                   validate, execute):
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

        def finalize(status, obj):
            by_key[key] = {
                "path": path,
                "fingerprint": fingerprint,
                "status": status,
                "response": copy.deepcopy(obj),
            }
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
        if day < self.max_day():
            return finalize(409, self.error_body("stale_time"))
        status, obj = execute(data)
        return finalize(status, obj)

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
        if route in ("get_advisory", "exploited"):
            adv = st["advisories"].get(path_id)
            if adv is None:
                raise e404()

        # ---- GET endpoints (no body/idempotency/stale) ----
        if route == "get_deployment":
            return 200, {"deployment": self.deployment_obj(dep)}
        if route == "get_advisory":
            return 200, {"advisory": self.advisory_obj(adv)}
        if route == "summary":
            return 200, self._summary()
        if route == "exposures":
            return 200, self._exposures(caller, query)

        # ---- POST endpoints: body stage ----
        body = self.parse_json_body(raw, parsed)

        if route == "releases":
            def validate(b):
                require_fields(b, {"package", "version", "day"})
                return {"package": v_package(b["package"]),
                        "version": v_version(b["version"]), "day": v_day(b)}

            def execute(d):
                rel = st["releases"].setdefault(d["package"], {})
                if d["version"] in rel:
                    return 409, self.error_body("already_released")
                rel[d["version"]] = d["day"]
                self.touch_day(d["day"])
                return 201, {"release": {"package": d["package"],
                                          "version": d["version"], "day": d["day"]}}
            return self.idempotent(caller, token, path, body, headers, replay, validate, execute)

        if route == "advisories":
            def validate(b):
                require_fields(b, {"advisory_id", "package", "ranges",
                                     "severity", "likelihood", "day"})
                sev = b["severity"]
                lik = b["likelihood"]
                if not is_int(sev) or not (0 <= sev <= 100):
                    raise e422()
                if not is_int(lik) or not (0 <= lik <= 1000):
                    raise e422()
                return {"advisory_id": v_id(b["advisory_id"]),
                        "package": v_package(b["package"]),
                        "ranges": v_ranges(b["ranges"]),
                        "severity": sev, "likelihood": lik, "day": v_day(b)}

            def execute(d):
                if d["advisory_id"] in st["advisories"]:
                    return 409, self.error_body("already_exists")
                adv_obj = {
                    "advisory_id": d["advisory_id"], "package": d["package"],
                    "ranges": d["ranges"], "severity": d["severity"],
                    "likelihood": d["likelihood"],
                    "published_day": d["day"], "exploited_day": None,
                }
                st["advisories"][d["advisory_id"]] = adv_obj
                for dep_id in list(st["deployments"].keys()):
                    dobj = st["deployments"][dep_id]
                    ver = dobj["packages"].get(d["package"])
                    if ver is not None and any(
                        range_contains(parse_ver(ver), r) for r in d["ranges"]
                    ):
                        om = st["exposures"].setdefault(dep_id, {})
                        om[d["advisory_id"]] = {
                            "deployment_id": dep_id,
                            "advisory_id": d["advisory_id"],
                            "package": d["package"],
                            "version": ver,
                            "opened_day": d["day"],
                            "fix_by": d["day"] + fix_by_delta(d["severity"]),
                        }
                self.touch_day(d["day"])
                return 201, {"advisory": self.advisory_obj(adv_obj)}
            return self.idempotent(caller, token, path, body, headers, replay, validate, execute)

        if route == "exploited":
            def validate(b):
                require_fields(b, {"day"})
                return {"day": v_day(b)}

            def execute(d):
                if adv["exploited_day"] is not None:
                    return 409, self.error_body("already_exploited")
                adv["exploited_day"] = d["day"]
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
                    if not isinstance(it, dict) or set(it.keys()) != {"package", "version"}:
                        raise e422()
                    p = v_package(it["package"])
                    v = v_version(it["version"])
                    if p in seen:
                        raise e422()
                    seen.add(p)
                    items.append({"package": p, "version": v})
                return {"day": day, "packages": items}

            def execute(d):
                for it in d["packages"]:
                    if it["version"] not in st["releases"].get(it["package"], {}):
                        return 409, self.error_body("unknown_release")
                dep["packages"] = {it["package"]: it["version"] for it in d["packages"]}
                dep["last_scan_day"] = d["day"]
                self.touch_day(d["day"])
                self.recompute_deployment(dep["deployment_id"], d["day"])
                return 200, {"deployment": self.deployment_obj(dep)}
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
        if doc["format"] != EXPORT_FORMAT:
            raise e422()
        state = doc["state"]
        if not isinstance(doc["checksum"], str) or not isinstance(state, dict):
            raise e422()
        digest = hashlib.sha256(canon(state).encode("utf-8")).hexdigest()
        if digest != doc["checksum"]:
            raise e422()
        validate_state_or_raise(state)
        return copy.deepcopy(state)

    # ------------------------------------------------------------ summary
    def _summary(self):
        day = self.max_day()
        cache_key = (self._version, day)
        if self._summary_cache is not None and self._summary_cache[0] == cache_key:
            return dict(self._summary_cache[1])
        st = self.state
        open_count = 0
        overdue = 0
        exploited_open = 0
        risk = 0
        for dep_id, by_adv in st["exposures"].items():
            dep = st["deployments"][dep_id]
            for aid, exp in by_adv.items():
                adv = st["advisories"][aid]
                open_count += 1
                if day > exp["fix_by"]:
                    overdue += 1
                if adv["exploited_day"] is not None:
                    exploited_open += 1
                risk += self.weight_on(dep["criticality"], adv["severity"],
                                       adv["exploited_day"], exp["fix_by"], day)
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
        after = None
        if "after" in query and query["after"]:
            raw_after = query["after"][0]
            parts = raw_after.split("/")
            if len(parts) != 2 or ID_RE.match(parts[0]) is None or ID_RE.match(parts[1]) is None:
                raise e422()
            after = (parts[0], parts[1])
        page = []
        has_more = False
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
                if after is not None and not ((dep_id, aid) > after):
                    continue
                if len(page) >= limit:
                    has_more = True
                    break
                page.append(self.exposure_obj(by_adv[aid], st["advisories"][aid]))
            if has_more:
                break
        return {"exposures": page, "has_more": has_more}

    # --------------------------------------------------------------- plans
    def compute_plan(self, day, slots):
        st = self.state
        if slots == 0:
            return []
        # sorted released versions per package (tuples parallel to strings)
        rel_sorted = {}
        for pkg, vers in st["releases"].items():
            lst = sorted(vers.keys(), key=parse_ver)
            rel_sorted[pkg] = (lst, [parse_ver(v) for v in lst])
        # advisories grouped by package, with their vulnerable index-intervals
        # over that package's sorted released versions (merged union per adv)
        adv_by_pkg = {}
        for adv in st["advisories"].values():
            if adv["published_day"] > day:
                continue
            adv_by_pkg.setdefault(adv["package"], []).append(adv)
        pkg_adv_info = {}

        def adv_info(pkg):
            if pkg in pkg_adv_info:
                return pkg_adv_info[pkg]
            entry = rel_sorted.get(pkg)
            out = []
            if entry is not None:
                vers, vtups = entry
                n = len(vers)
                for adv in adv_by_pkg.get(pkg, []):
                    intervals = []
                    for r in adv["ranges"]:
                        ilo = bisect.bisect_left(vtups, parse_ver(r["introduced"])) \
                            if r["introduced"] is not None else 0
                        ihi = bisect.bisect_left(vtups, parse_ver(r["fixed"])) \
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
            pkg_adv_info[pkg] = out
            return out

        def model_open(dep, pkg, cur_ver):
            """Advisories this dep is exposed to for pkg, derived directly
            from what it runs and the published advisories (not from the
            stored exposure map).  fix_by comes from the stored exposure
            when present, else an approximation used only for ranking."""
            curt = parse_ver(cur_ver)
            stored = st["exposures"].get(dep["deployment_id"], {})
            out = []
            for adv, merged in adv_info(pkg):
                if any(range_contains(curt, r) for r in adv["ranges"]):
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

        def closing_candidate(pkg, ci, open_list, dep, cur_ver):
            """Smallest released index >ci outside the union of the
            highest-today-weight closable advisory, or None.  Direct
            interval-gap check over that advisory's merged union."""
            vers, vtups = rel_sorted[pkg]
            n = len(vers)
            ranked = sorted(
                open_list,
                key=lambda t: -self.weight_on(dep["criticality"], t[0]["severity"],
                                              t[0]["exploited_day"], t[2], day),
            )
            for adv, merged, fix_by in ranked:
                pos = ci + 1
                for ilo, ihi in merged:
                    if ihi <= pos:
                        continue
                    if ilo > pos:
                        break
                    pos = max(pos, ihi)
                    if pos >= n:
                        break
                if pos < n:
                    return vers[pos]
            return None

        groups = []
        model_cache = {}  # (dep_id, pkg) -> (dep, cur_ver, ci, open_list)
        for dep in st["deployments"].values():
            if (day % 7) not in dep["windows"]:
                continue
            dep_id = dep["deployment_id"]
            horizon = 1
            while horizon <= 7 and ((day + horizon) % 7) not in dep["windows"]:
                horizon += 1
            if horizon > 7:
                horizon = 7
            for pkg, cur_ver in dep["packages"].items():
                entry = rel_sorted.get(pkg)
                if entry is None:
                    continue
                vers, vtups = entry
                n = len(vers)
                curt = parse_ver(cur_ver)
                ci = bisect.bisect_left(vtups, curt)
                if ci >= n or vtups[ci] != curt or ci + 1 >= n:
                    continue
                open_list = model_open(dep, pkg, cur_ver)
                if not open_list:
                    continue
                model_cache[(dep_id, pkg)] = (dep, cur_ver, ci, open_list)
                diff_val = [0] * (n + 2)
                diff_cnt = [0] * (n + 2)
                for adv, merged, fix_by in open_list:
                    w = 0
                    for t in range(day, day + horizon):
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
                best_val = -1
                best_cnt = -1
                best_j = None
                run_val = 0
                run_cnt = 0
                for j in range(n):
                    run_val += diff_val[j]
                    run_cnt += diff_cnt[j]
                    if j <= ci:
                        continue
                    if run_val > best_val or (run_val == best_val and run_cnt > best_cnt):
                        best_val, best_cnt, best_j = run_val, run_cnt, j
                if best_j is None or best_cnt <= 0:
                    continue
                groups.append({
                    "deployment_id": dep_id,
                    "package": pkg,
                    "version": vers[best_j],
                    "value": best_val,
                    "count": best_cnt,
                })
        groups.sort(key=lambda g: (-g["value"], -g["count"],
                                   g["deployment_id"], g["package"]))
        chosen = groups[:slots]
        if len(chosen) >= slots:
            return [
                {"deployment_id": g["deployment_id"], "package": g["package"],
                 "version": g["version"]}
                for g in chosen
            ]
        # Rule-4 repair pass (only when slots remain): verify every chosen
        # upgrade really closes a model-open exposure, replace/drop if not,
        # then add a closing upgrade for every remaining eligible
        # deployment/package with a closable model-open exposure.
        final = []
        chosen_set = set()
        for g in chosen:
            key = (g["deployment_id"], g["package"])
            dep, cur_ver, ci, open_list = model_cache[key]
            vt = parse_ver(g["version"])
            closes = any(
                not any(range_contains(vt, r) for r in adv["ranges"])
                for adv, merged, fix_by in open_list
            )
            if closes:
                final.append(g)
                chosen_set.add(key)
            else:
                repl = closing_candidate(g["package"], ci, open_list, dep, cur_ver)
                if repl is not None:
                    final.append({"deployment_id": g["deployment_id"],
                                  "package": g["package"], "version": repl,
                                  "value": g["value"], "count": g["count"]})
                    chosen_set.add(key)
        for key in sorted(model_cache.keys()):
            if len(final) >= slots:
                break
            if key in chosen_set:
                continue
            dep, cur_ver, ci, open_list = model_cache[key]
            cand = closing_candidate(key[1], ci, open_list, dep, cur_ver)
            if cand is not None:
                final.append({"deployment_id": key[0], "package": key[1],
                              "version": cand, "value": 0, "count": 1})
                chosen_set.add(key)
        return [
            {"deployment_id": g["deployment_id"], "package": g["package"],
             "version": g["version"]}
            for g in final
        ]
