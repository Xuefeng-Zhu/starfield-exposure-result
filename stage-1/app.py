import json, os, re, sqlite3, threading, hashlib, copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

DB_PATH = os.environ.get("STATE_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "state.db"))
LOCK = threading.RLock()
VER_RE = re.compile(r'^(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})$')
PKG_RE = re.compile(r'^[a-z0-9][a-z0-9-]{0,63}$')
ID_RE = re.compile(r'^[A-Za-z0-9_.:-]{1,64}$')

def vtuple(v):
    return tuple(int(x) for x in v.split('.'))
def valid_version(v): return isinstance(v,str) and bool(VER_RE.match(v))
def valid_pkg(v): return isinstance(v,str) and bool(PKG_RE.match(v))
def valid_id(v): return isinstance(v,str) and bool(ID_RE.match(v))
def is_int(v): return isinstance(v,int) and not isinstance(v,bool)

class Err(Exception):
    def __init__(self,status,code,msg=""): self.status=status; self.code=code; self.msg=msg or code
def E422(m="validation_failed"): raise Err(422,"validation_failed",m)
def E404(m="not_found"): raise Err(404,"not_found",m)
def E409(c,m=""): raise Err(409,c,m or c)
def E401(): raise Err(401,"unauthenticated","unauthenticated")
def E403(): raise Err(403,"forbidden","forbidden")

# ---------- DB ----------
def connect():
    os.makedirs(os.path.dirname(DB_PATH),exist_ok=True)
    c=sqlite3.connect(DB_PATH,timeout=30,isolation_level=None,check_same_thread=False)
    c.row_factory=sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL"); c.execute("PRAGMA synchronous=FULL"); c.execute("PRAGMA foreign_keys=ON")
    c.executescript("""
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS tokens(token TEXT PRIMARY KEY, caller TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS token_history(token TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS teams(team_id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS deployments(deployment_id TEXT PRIMARY KEY, team_id TEXT NOT NULL, criticality INTEGER NOT NULL, windows TEXT NOT NULL, last_scan_day INTEGER, packages TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS changes(deployment_id TEXT NOT NULL, day INTEGER NOT NULL, criticality INTEGER, windows TEXT);
CREATE TABLE IF NOT EXISTS releases(pkg TEXT NOT NULL, version TEXT NOT NULL, day INTEGER NOT NULL, PRIMARY KEY(pkg,version));
CREATE TABLE IF NOT EXISTS advisories(advisory_id TEXT PRIMARY KEY, pkg TEXT NOT NULL, ranges TEXT NOT NULL, severity INTEGER NOT NULL, likelihood INTEGER NOT NULL, published_day INTEGER NOT NULL, exploited_day INTEGER);
CREATE TABLE IF NOT EXISTS exposures(deployment_id TEXT NOT NULL, advisory_id TEXT NOT NULL, pkg TEXT NOT NULL, version TEXT NOT NULL, opened_day INTEGER NOT NULL, fix_by INTEGER NOT NULL, PRIMARY KEY(deployment_id,advisory_id));
CREATE TABLE IF NOT EXISTS plans(day INTEGER PRIMARY KEY, slots INTEGER NOT NULL, upgrades TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS idem(caller TEXT NOT NULL, key TEXT NOT NULL, path TEXT NOT NULL, body TEXT NOT NULL, status INTEGER NOT NULL, resp TEXT NOT NULL, PRIMARY KEY(caller,key));
""")
    return c
DB=connect()

def get_maxday(c):
    r=c.execute("SELECT v FROM meta WHERE k='max_day'").fetchone()
    return int(r["v"]) if r else 0
def set_maxday(c,d):
    if d>get_maxday(c): c.execute("INSERT INTO meta(k,v) VALUES('max_day',?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",(str(d),))

def in_range(v,rng):
    if rng.get("introduced") is not None and vtuple(v)<vtuple(rng["introduced"]): return False
    if rng.get("fixed") is not None and not (vtuple(v)<vtuple(rng["fixed"])): return False
    return True

def fix_by(opened,sev):
    return opened + (7 if sev>=90 else 30 if sev>=70 else 90 if sev>=40 else 180)

def dep_obj(c,row):
    return {"deployment_id":row["deployment_id"],"team_id":row["team_id"],"criticality":row["criticality"],
            "windows":json.loads(row["windows"]),"packages":json.loads(row["packages"]),"last_scan_day":row["last_scan_day"]}

def adv_obj(r):
    if r is None: return None
    return {"advisory_id":r["advisory_id"],"package":r["pkg"],"ranges":json.loads(r["ranges"]),"severity":r["severity"],"likelihood":r["likelihood"],"published_day":r["published_day"],"exploited_day":r["exploited_day"]}

def recompute_exposures(c, deployment_id, day):
    # after scan for that deployment
    dep=c.execute("SELECT * FROM deployments WHERE deployment_id=?",(deployment_id,)).fetchone()
    pkgs={p["package"]:p["version"] for p in json.loads(dep["packages"])}
    advs=c.execute("SELECT * FROM advisories").fetchall()
    holding={}
    for a in advs:
        if a["pkg"] in pkgs and any(in_range(pkgs[a["pkg"]],r) for r in json.loads(a["ranges"])):
            holding[a["advisory_id"]]=(a,pkgs[a["pkg"]])
    open_rows={r["advisory_id"]:r for r in c.execute("SELECT * FROM exposures WHERE deployment_id=?",(deployment_id,)).fetchall()}
    for aid,row in open_rows.items():
        if aid not in holding:
            c.execute("DELETE FROM exposures WHERE deployment_id=? AND advisory_id=?",(deployment_id,aid))
        else:
            # same exposure continues; update version/pkg if changed
            c.execute("UPDATE exposures SET version=?,pkg=? WHERE deployment_id=? AND advisory_id=?",(holding[aid][1],holding[aid][0]["pkg"],deployment_id,aid))
    for aid,(a,ver) in holding.items():
        if aid not in open_rows:
            fb=fix_by(day,a["severity"])
            c.execute("INSERT INTO exposures(deployment_id,advisory_id,pkg,version,opened_day,fix_by) VALUES(?,?,?,?,?,?)",(deployment_id,aid,a["pkg"],ver,day,fb))

def recompute_for_new_advisory(c, adv_row, day):
    advs_pkg=adv_row["pkg"]; ranges=json.loads(adv_row["ranges"])
    for dep in c.execute("SELECT * FROM deployments").fetchall():
        pkgs={p["package"]:p["version"] for p in json.loads(dep["packages"])}
        if advs_pkg in pkgs and any(in_range(pkgs[advs_pkg],r) for r in ranges):
            fb=fix_by(day,adv_row["severity"])
            c.execute("INSERT OR IGNORE INTO exposures(deployment_id,advisory_id,pkg,version,opened_day,fix_by) VALUES(?,?,?,?,?,?)",(dep["deployment_id"],adv_row["advisory_id"],advs_pkg,pkgs[advs_pkg],day,fb))

def weight(c, exp_row, dep_row, adv_row, d):
    crit=dep_row["criticality"]
    # changes history: latest change with day<=d (changes are forward-only; current if none later)
    ch=c.execute("SELECT * FROM changes WHERE deployment_id=? AND day<=? ORDER BY day DESC LIMIT 1",(dep_row["deployment_id"],d)).fetchone()
    # reconstruction: start from initial? We stored changes only deltas; need base. Use stored initial in meta? Simpler: if ch exists, crit = ch.criticality if not null else previous... fallback current if ch is the latest overall. For our uses d>=all change days, current is correct.
    # Use current criticality when d >= latest change day (normal case)
    latest=c.execute("SELECT MAX(day) mx FROM changes WHERE deployment_id=?",(dep_row["deployment_id"],)).fetchone()["mx"]
    if latest is None or d>=latest:
        crit=dep_row["criticality"]
    elif ch is not None and ch["criticality"] is not None:
        crit=ch["criticality"]
    mult_expl=10 if (adv_row["exploited_day"] is not None and adv_row["exploited_day"]<=d) else 1
    mult_over=5 if d>exp_row["fix_by"] else 1
    return crit*adv_row["severity"]*mult_expl*mult_over

# ---------- validation helpers ----------
def check_obj(body, allowed, required):
    if not isinstance(body,dict): E422()
    if set(body.keys())-set(allowed): E422("unknown field")
    for f in required:
        if f not in body: E422("missing "+f)
def check_day(body):
    if not is_int(body.get("day")) or body["day"]<0: E422("day")
def check_windows(v):
    if not isinstance(v,list) or len(v)==0: E422("windows")
    if any(not is_int(x) or x<0 or x>6 for x in v): E422("windows")
    if len(set(v))!=len(v): E422("windows distinct")
def check_crit(v):
    if not is_int(v) or v<1 or v>5: E422("criticality")

def stale_check(c,day):
    if day<get_maxday(c): E409("stale_time")

# ---------- auth ----------
def caller_of(c, token):
    if not token: E401()
    r=c.execute("SELECT caller FROM tokens WHERE token=?",(token,)).fetchone()
    if not r: E401()
    return r["caller"]  # feed|scanner|ops|team:<id>

def require(caller, allowed):
    # allowed: set of kinds; team special
    kind = caller.split(":")[0]
    if kind not in allowed: E403()

# ---------- handlers (return status,obj_or_None) ----------
def h_reset(c, body):
    # validate fully before changing
    if not isinstance(body,dict): E422()
    if set(body.keys())!={"teams","deployments","feed_token","scanner_token","ops_token"}: E422()
    teams=body["teams"]; deps=body["deployments"]
    if not isinstance(teams,list) or not isinstance(deps,list): E422()
    toks=[]
    for t in teams:
        if not isinstance(t,dict) or set(t.keys())!={"team_id","token"}: E422()
        if not valid_id(t["team_id"]): E422()
        if not isinstance(t["token"],str) or not t["token"]: E422()
        toks.append(t["token"])
    team_ids=[t["team_id"] for t in teams]
    if len(set(team_ids))!=len(team_ids): E422()
    for f in ("feed_token","scanner_token","ops_token"):
        if not isinstance(body[f],str) or not body[f]: E422()
        toks.append(body[f])
    if len(set(toks))!=len(toks): E422("duplicate token")
    dep_ids=[]
    for d in deps:
        if not isinstance(d,dict) or set(d.keys())!={"deployment_id","team_id","criticality","windows"}: E422()
        if not valid_id(d["deployment_id"]) or not valid_id(d["team_id"]): E422()
        check_crit(d["criticality"]); check_windows(d["windows"])
        if d["team_id"] not in team_ids: E422("unknown team in reset")
        dep_ids.append(d["deployment_id"])
    if len(set(dep_ids))!=len(dep_ids): E422()
    # wipe in same transaction (caller wraps)
    for tbl in ["tokens","token_history","teams","deployments","changes","releases","advisories","exposures","plans","idem"]:
        c.execute(f"DELETE FROM {tbl}")
    c.execute("DELETE FROM meta")
    c.execute("INSERT INTO meta(k,v) VALUES('max_day','0')")
    c.execute("INSERT INTO meta(k,v) VALUES('init_crit','{}')")  # placeholder
    for t in teams:
        c.execute("INSERT INTO teams(team_id) VALUES(?)",(t["team_id"],))
        c.execute("INSERT INTO tokens(token,caller) VALUES(?,?)",(t["token"],"team:"+t["team_id"]))
        c.execute("INSERT INTO token_history(token) VALUES(?)",(t["token"],))
    for tok,caller in [(body["feed_token"],"feed"),(body["scanner_token"],"scanner"),(body["ops_token"],"ops")]:
        c.execute("INSERT INTO tokens(token,caller) VALUES(?,?)",(tok,caller))
        c.execute("INSERT INTO token_history(token) VALUES(?)",(tok,))
    init={}
    for d in deps:
        init[d["deployment_id"]]=d["criticality"]
        c.execute("INSERT INTO deployments(deployment_id,team_id,criticality,windows,last_scan_day,packages) VALUES(?,?,?,?,NULL,'[]')",(d["deployment_id"],d["team_id"],d["criticality"],json.dumps(sorted(d["windows"]))))
    c.execute("UPDATE meta SET v=? WHERE k='init_crit'",(json.dumps(init),))
    return 204,None

def export_state(c):
    st={}
    st["max_day"]=get_maxday(c)
    st["tokens"]=[dict(r) for r in c.execute("SELECT * FROM tokens ORDER BY token").fetchall()]
    st["token_history"]=[r["token"] for r in c.execute("SELECT * FROM token_history ORDER BY token").fetchall()]
    st["teams"]=[r["team_id"] for r in c.execute("SELECT * FROM teams ORDER BY team_id").fetchall()]
    st["deployments"]=[dict(r) for r in c.execute("SELECT * FROM deployments ORDER BY deployment_id").fetchall()]
    st["changes"]=[dict(r) for r in c.execute("SELECT * FROM changes ORDER BY deployment_id,day,rowid").fetchall()]
    st["releases"]=[dict(r) for r in c.execute("SELECT * FROM releases ORDER BY pkg,version").fetchall()]
    st["advisories"]=[dict(r) for r in c.execute("SELECT * FROM advisories ORDER BY advisory_id").fetchall()]
    st["exposures"]=[dict(r) for r in c.execute("SELECT * FROM exposures ORDER BY deployment_id,advisory_id").fetchall()]
    st["plans"]=[dict(r) for r in c.execute("SELECT * FROM plans ORDER BY day").fetchall()]
    st["idem"]=[dict(r) for r in c.execute("SELECT * FROM idem ORDER BY caller,key").fetchall()]
    r=c.execute("SELECT v FROM meta WHERE k='init_crit'").fetchone()
    st["init_crit"]=json.loads(r["v"]) if r else {}
    return st

def h_import(c, body):
    if not isinstance(body,dict) or set(body.keys())!={"format","state","checksum"}: E422()
    if body["format"]!="exposure-stage1-v1": E422()
    st=body["state"]
    if not isinstance(st,dict): E422()
    canon=json.dumps(st,sort_keys=True,separators=(',',':'))
    if hashlib.sha256(canon.encode()).hexdigest()!=body["checksum"]: E422("checksum")
    # structural sanity
    need=["max_day","tokens","token_history","teams","deployments","changes","releases","advisories","exposures","plans","idem","init_crit"]
    if set(st.keys())!=set(need): E422()
    if not is_int(st["max_day"]) or st["max_day"]<0: E422()
    for k in need[1:]:
        if not isinstance(st[k],(list,dict)): E422()
    try:
        for tbl in ["tokens","token_history","teams","deployments","changes","releases","advisories","exposures","plans","idem"]:
            c.execute(f"DELETE FROM {tbl}")
        c.execute("DELETE FROM meta")
        c.execute("INSERT INTO meta(k,v) VALUES('max_day',?)",(str(st["max_day"]),))
        c.execute("INSERT INTO meta(k,v) VALUES('init_crit',?)",(json.dumps(st["init_crit"]),))
        for r in st["tokens"]: c.execute("INSERT INTO tokens(token,caller) VALUES(?,?)",(r["token"],r["caller"]))
        for t in st["token_history"]: c.execute("INSERT INTO token_history(token) VALUES(?)",(t,))
        for t in st["teams"]: c.execute("INSERT INTO teams(team_id) VALUES(?)",(t,))
        for r in st["deployments"]: c.execute("INSERT INTO deployments VALUES(?,?,?,?,?,?)",(r["deployment_id"],r["team_id"],r["criticality"],r["windows"],r["last_scan_day"],r["packages"]))
        for r in st["changes"]: c.execute("INSERT INTO changes(deployment_id,day,criticality,windows) VALUES(?,?,?,?)",(r["deployment_id"],r["day"],r["criticality"],r["windows"]))
        for r in st["releases"]: c.execute("INSERT INTO releases VALUES(?,?,?)",(r["pkg"],r["version"],r["day"]))
        for r in st["advisories"]: c.execute("INSERT INTO advisories VALUES(?,?,?,?,?,?,?)",(r["advisory_id"],r["pkg"],r["ranges"],r["severity"],r["likelihood"],r["published_day"],r["exploited_day"]))
        for r in st["exposures"]: c.execute("INSERT INTO exposures VALUES(?,?,?,?,?,?)",(r["deployment_id"],r["advisory_id"],r["pkg"],r["version"],r["opened_day"],r["fix_by"]))
        for r in st["plans"]: c.execute("INSERT INTO plans VALUES(?,?,?)",(r["day"],r["slots"],r["upgrades"]))
        for r in st["idem"]: c.execute("INSERT INTO idem VALUES(?,?,?,?,?,?)",(r["caller"],r["key"],r["path"],r["body"],r["status"],r["resp"]))
    except Exception as e:
        raise Err(422,"validation_failed",str(e))
    return 204,None

# idempotency wrapper: checks replay/reuse, else runs fn which returns (status,obj); stores result even refusals from Err? Store Err responses too.
def with_idem(c, caller, key, path, raw_body_bytes, fn):
    if not isinstance(key,str) or not (1<=len(key)<=200): E422("idempotency key")
    body_text=raw_body_bytes.decode('utf-8','replace')
    # canonical body for comparison: parsed json canonical if parseable else raw
    try: canon=json.dumps(json.loads(body_text),sort_keys=True,separators=(',',':'))
    except Exception: canon=body_text
    row=c.execute("SELECT * FROM idem WHERE caller=? AND key=?",(caller,key)).fetchone()
    if row:
        if row["path"]!=path or row["body"]!=canon: E409("idempotency_key_reuse")
        resp=json.loads(row["resp"]) if row["resp"] else None
        return row["status"], resp, True
    # run; capture Err response to store (but validation 422 from body parsing happen before? caller already validated body shape before calling? Order: body validated inside fn before replay? Spec order body before repeated key, but replay check above precedes fn body validation. To respect order, handlers do body validation first in a pre-step. Our dispatch validates before with_idem where feasible.)
    try:
        status,obj = fn()
    except Err as e:
        # store refusal (except 401/403 shouldn't happen due auth earlier; still store? spec includes refusals)
        resp_obj={"error":{"code":e.code,"message":e.msg}}
        c.execute("INSERT INTO idem(caller,key,path,body,status,resp) VALUES(?,?,?,?,?,?)",(caller,key,path,canon,e.status,json.dumps(resp_obj)))
        raise
    resp_text=json.dumps(obj) if obj is not None else ""
    c.execute("INSERT INTO idem(caller,key,path,body,status,resp) VALUES(?,?,?,?,?,?)",(caller,key,path,canon,status,resp_text))
    return status,obj,False

def store_idem_error(c,caller,key,path,raw,e):
    pass

# Main dispatch returns (status,obj)
def handle(method, path, query, headers, raw):
    # returns tuple; raises Err
    c=DB
    # health
    if path=="/health" and method=="GET": return 200,{"ok":True}
    if path.startswith("/_test/"):
        if method=="POST" and path=="/_test/reset":
            body=parse_json(raw)
            return h_reset(c,body)
        if method=="GET" and path=="/_test/export":
            st=export_state(c)
            canon=json.dumps(st,sort_keys=True,separators=(',',':'))
            return 200,{"format":"exposure-stage1-v1","state":st,"checksum":hashlib.sha256(canon.encode()).hexdigest()}
        if method=="POST" and path=="/_test/import":
            body=parse_json(raw)
            return h_import(c,body)
        E404()
    # auth
    auth=headers.get("authorization","")
    token=None
    if auth.startswith("Bearer "): token=auth[7:]
    caller=caller_of(c,token)
    kind=caller.split(":")[0]

    # routing patterns
    parts=[p for p in path.split("/") if p!='']
    # helpers closures
    def body_json():
        return parse_json(raw)
    def idem_key():
        k=headers.get("idempotency-key")
        if k is None: E422("missing idempotency key")
        return k

    # POST /tokens ops
    if method=="POST" and path=="/tokens":
        if kind!="ops": E403()
        body=body_json()
        # validate shape
        if not isinstance(body,dict): E422()
        if set(body.keys())-{"team_id","token","day","role","feed","scanner"}: E422()
        if "token" not in body or "day" not in body: E422()
        if not isinstance(body["token"],str) or not body["token"]: E422()
        check_day(body)
        selectors=[s for s in ("role","feed","scanner","team_id") if s in body]
        # determine target caller
        target=None; team_id=None
        if "role" in body:
            if body["role"] not in ("feed","scanner","team"): E422()
            if len(selectors)>1 and not (body["role"]=="team" and set(selectors)=={"role","team_id"}): E422("selector combo")
            if body["role"]=="team":
                if "team_id" not in body: E422()
                team_id=body["team_id"]
            else:
                target=body["role"]
        elif "feed" in body:
            if body["feed"] is not True: E422()
            if len(selectors)>1: E422()
            target="feed"
        elif "scanner" in body:
            if body["scanner"] is not True: E422()
            if len(selectors)>1: E422()
            target="scanner"
        elif "team_id" in body:
            team_id=body["team_id"]
        else: E422("no selector")
        if team_id is not None and not valid_id(team_id): E422()
        key=idem_key()
        if not (1<=len(key)<=200): E422()
        def fn():
            stale_check(c,body["day"])
            if team_id is not None:
                if not c.execute("SELECT 1 FROM teams WHERE team_id=?",(team_id,)).fetchone(): E404()
                tgt="team:"+team_id
            else: tgt=target
            if c.execute("SELECT 1 FROM token_history WHERE token=?",(body["token"],)).fetchone(): E409("token_taken")
            # rotate: delete old token(s) for caller
            c.execute("DELETE FROM tokens WHERE caller=?",(tgt,))
            c.execute("INSERT INTO tokens(token,caller) VALUES(?,?)",(body["token"],tgt))
            c.execute("INSERT INTO token_history(token) VALUES(?)",(body["token"],))
            set_maxday(c,body["day"])
            if team_id is not None: obj={"token":{"team_id":team_id,"day":body["day"]}}
            else: obj={"token":{"role":tgt,"day":body["day"]}}
            return 200,obj
        status,obj,replayed=with_idem(c,caller,key,path,raw,fn)
        if not replayed: pass
        return status,obj

    if method=="POST" and path=="/releases":
        if kind!="feed": E403()
        body=body_json(); check_obj(body,{"package","version","day"},{"package","version","day"})
        if not valid_pkg(body["package"]): E422()
        if not valid_version(body["version"]): E422()
        check_day(body); key=idem_key()
        def fn():
            stale_check(c,body["day"])
            if c.execute("SELECT 1 FROM releases WHERE pkg=? AND version=?",(body["package"],body["version"])).fetchone(): E409("already_released")
            c.execute("INSERT INTO releases VALUES(?,?,?)",(body["package"],body["version"],body["day"]))
            set_maxday(c,body["day"])
            return 201,{"release":{"package":body["package"],"version":body["version"],"day":body["day"]}}
        s,o,_=with_idem(c,caller,key,path,raw,fn); return s,o

    if method=="POST" and path=="/advisories":
        if kind!="feed": E403()
        body=body_json(); check_obj(body,{"advisory_id","package","ranges","severity","likelihood","day"},{"advisory_id","package","ranges","severity","likelihood","day"})
        if not valid_id(body["advisory_id"]): E422()
        if not valid_pkg(body["package"]): E422()
        if not isinstance(body["ranges"],list) or not (1<=len(body["ranges"])<=10): E422()
        for r in body["ranges"]:
            if not isinstance(r,dict) or set(r.keys())!={"introduced","fixed"}: E422()
            for f in ("introduced","fixed"):
                if r[f] is not None and not valid_version(r[f]): E422()
            if r["introduced"] is not None and r["fixed"] is not None and not (vtuple(r["introduced"])<vtuple(r["fixed"])): E422()
        if not is_int(body["severity"]) or not (0<=body["severity"]<=100): E422()
        if not is_int(body["likelihood"]) or not (0<=body["likelihood"]<=1000): E422()
        check_day(body); key=idem_key()
        def fn():
            stale_check(c,body["day"])
            if c.execute("SELECT 1 FROM advisories WHERE advisory_id=?",(body["advisory_id"],)).fetchone(): E409("already_exists")
            c.execute("INSERT INTO advisories VALUES(?,?,?,?,?,?,NULL)",(body["advisory_id"],body["package"],json.dumps(body["ranges"]),body["severity"],body["likelihood"],body["day"]))
            row=c.execute("SELECT * FROM advisories WHERE advisory_id=?",(body["advisory_id"],)).fetchone()
            recompute_for_new_advisory(c,row,body["day"])
            set_maxday(c,body["day"])
            return 201,{"advisory":adv_obj(row)}
        s,o,_=with_idem(c,caller,key,path,raw,fn); return s,o

    if method=="GET" and len(parts)==2 and parts[0]=="advisories":
        if kind!="ops": E403()
        row=c.execute("SELECT * FROM advisories WHERE advisory_id=?",(parts[1],)).fetchone()
        if not row: E404()
        return 200,{"advisory":adv_obj(row)}

    if method=="POST" and len(parts)==3 and parts[0]=="advisories" and parts[2]=="exploited":
        if kind!="feed": E403()
        row=c.execute("SELECT * FROM advisories WHERE advisory_id=?",(parts[1],)).fetchone()
        if not row: E404()
        body=body_json(); check_obj(body,{"day"},{"day"}); check_day(body); key=idem_key()
        def fn():
            stale_check(c,body["day"])
            r=c.execute("SELECT * FROM advisories WHERE advisory_id=?",(parts[1],)).fetchone()
            if r["exploited_day"] is not None: E409("already_exploited")
            c.execute("UPDATE advisories SET exploited_day=? WHERE advisory_id=?",(body["day"],parts[1]))
            set_maxday(c,body["day"])
            r=c.execute("SELECT * FROM advisories WHERE advisory_id=?",(parts[1],)).fetchone()
            return 200,{"advisory":adv_obj(r)}
        s,o,_=with_idem(c,caller,key,path,raw,fn); return s,o

    if method=="POST" and len(parts)==3 and parts[0]=="deployments" and parts[2]=="scans":
        if kind!="scanner": E403()
        dep=c.execute("SELECT * FROM deployments WHERE deployment_id=?",(parts[1],)).fetchone()
        if not dep: E404()
        body=body_json(); check_obj(body,{"day","packages"},{"day","packages"}); check_day(body)
        if not isinstance(body["packages"],list): E422()
        seen=set()
        for p in body["packages"]:
            if not isinstance(p,dict) or set(p.keys())!={"package","version"}: E422()
            if not valid_pkg(p["package"]) or not valid_version(p["version"]): E422()
            if p["package"] in seen: E422("duplicate package")
            seen.add(p["package"])
        key=idem_key()
        def fn():
            stale_check(c,body["day"])
            for p in body["packages"]:
                if not c.execute("SELECT 1 FROM releases WHERE pkg=? AND version=?",(p["package"],p["version"])).fetchone(): E409("unknown_release")
            pkgs=sorted(body["packages"],key=lambda x:x["package"])
            c.execute("UPDATE deployments SET packages=?,last_scan_day=? WHERE deployment_id=?",(json.dumps(pkgs),body["day"],parts[1]))
            recompute_exposures(c,parts[1],body["day"])
            set_maxday(c,body["day"])
            dep2=c.execute("SELECT * FROM deployments WHERE deployment_id=?",(parts[1],)).fetchone()
            return 200,{"deployment":dep_obj(c,dep2)}
        s,o,_=with_idem(c,caller,key,path,raw,fn); return s,o

    if method=="POST" and len(parts)==3 and parts[0]=="deployments" and parts[2]=="changes":
        if kind!="ops": E403()
        dep=c.execute("SELECT * FROM deployments WHERE deployment_id=?",(parts[1],)).fetchone()
        if not dep: E404()
        body=body_json(); check_obj(body,{"day","criticality","windows"},{"day"})
        if "criticality" not in body and "windows" not in body: E422()
        if "criticality" in body: check_crit(body["criticality"])
        if "windows" in body: check_windows(body["windows"])
        check_day(body); key=idem_key()
        def fn():
            stale_check(c,body["day"])
            newcrit=body.get("criticality",dep["criticality"]) if False else None
            row=c.execute("SELECT * FROM deployments WHERE deployment_id=?",(parts[1],)).fetchone()
            nc=body["criticality"] if "criticality" in body else row["criticality"]
            nw=sorted(body["windows"]) if "windows" in body else json.loads(row["windows"])
            c.execute("UPDATE deployments SET criticality=?,windows=? WHERE deployment_id=?",(nc,json.dumps(nw),parts[1]))
            c.execute("INSERT INTO changes(deployment_id,day,criticality,windows) VALUES(?,?,?,?)",(parts[1],body["day"],body.get("criticality"),json.dumps(sorted(body["windows"])) if "windows" in body else None))
            set_maxday(c,body["day"])
            row2=c.execute("SELECT * FROM deployments WHERE deployment_id=?",(parts[1],)).fetchone()
            return 200,{"deployment":dep_obj(c,row2)}
        s,o,_=with_idem(c,caller,key,path,raw,fn); return s,o

    if method=="GET" and len(parts)==2 and parts[0]=="deployments":
        dep=c.execute("SELECT * FROM deployments WHERE deployment_id=?",(parts[1],)).fetchone()
        if kind=="team":
            if not dep: E404()
            if caller!="team:"+dep["team_id"]: E404()
        elif kind=="ops":
            if not dep: E404()
        else: E403()
        return 200,{"deployment":dep_obj(c,dep)}

    if method=="GET" and path=="/exposures":
        if kind not in ("team","ops"): E403()
        # query validation
        for k in query.keys():
            if k not in ("deployment_id","limit","after"): E422("query")
        limit=100
        if "limit" in query:
            try: limit=int(query["limit"][0])
            except: E422()
            if str(limit)!=query["limit"][0].strip() and not re.match(r'^-?\d+$',query["limit"][0]): E422()
            if limit<1 or limit>500: E422()
        after=None
        if "after" in query:
            a=query["after"][0]
            if a.count("/")!=1: E422()
            d1,a1=a.split("/")
            if not d1 or not a1: E422()
            after=(d1,a1)
        dep_filter=None
        if "deployment_id" in query:
            dep_filter=query["deployment_id"][0]
            dep=c.execute("SELECT * FROM deployments WHERE deployment_id=?",(dep_filter,)).fetchone()
            if not dep: E404()
            if kind=="team" and caller!="team:"+dep["team_id"]: E404()
        rows=c.execute("SELECT * FROM exposures ORDER BY deployment_id,advisory_id").fetchall()
        maxday=get_maxday(c)
        out=[]
        for r in rows:
            dep=c.execute("SELECT * FROM deployments WHERE deployment_id=?",(r["deployment_id"],)).fetchone()
            if kind=="team" and caller!="team:"+dep["team_id"]: continue
            if dep_filter and r["deployment_id"]!=dep_filter: continue
            adv=c.execute("SELECT * FROM advisories WHERE advisory_id=?",(r["advisory_id"],)).fetchone()
            if after and not ((r["deployment_id"],r["advisory_id"])>after): continue
            out.append({"deployment_id":r["deployment_id"],"advisory_id":r["advisory_id"],"package":r["pkg"],"version":r["version"],"opened_day":r["opened_day"],"fix_by":r["fix_by"],"exploited":adv["exploited_day"] is not None,"overdue":maxday>r["fix_by"]})
        has_more=len(out)>limit
        return 200,{"exposures":out[:limit],"has_more":has_more}

    if method=="POST" and path=="/plans":
        if kind!="ops": E403()
        body=body_json(); check_obj(body,{"day","slots"},{"day","slots"})
        check_day(body)
        if not is_int(body["slots"]) or not (0<=body["slots"]<=1000): E422()
        key=idem_key()
        def fn():
            stale_check(c,body["day"])
            if c.execute("SELECT 1 FROM plans WHERE day=?",(body["day"],)).fetchone(): E409("already_planned")
            d=body["day"]; slots=body["slots"]
            candidates=[]
            for r in c.execute("SELECT * FROM exposures ORDER BY deployment_id,advisory_id").fetchall():
                dep=c.execute("SELECT * FROM deployments WHERE deployment_id=?",(r["deployment_id"],)).fetchone()
                if d%7 not in json.loads(dep["windows"]): continue
                adv=c.execute("SELECT * FROM advisories WHERE advisory_id=?",(r["advisory_id"],)).fetchone()
                cur_ver=r["version"]
                # some released newer that closes?
                rels=c.execute("SELECT * FROM releases WHERE pkg=?",(r["pkg"],)).fetchall()
                closing=[rel["version"] for rel in rels if vtuple(rel["version"])>vtuple(cur_ver) and not any(in_range(rel["version"],rng) for rng in json.loads(adv["ranges"]))]
                if not closing: continue
                w=weight(c,r,dep,adv,d)
                candidates.append(( -w, r["deployment_id"], r["advisory_id"], dep, adv, r, sorted(closing,key=vtuple)))
            candidates.sort(key=lambda x:(x[0],x[1],x[2]))
            upgrades=[]; used=set()
            for negw,dep_id,adv_id,dep,adv,r,closing in candidates:
                if len(upgrades)>=slots: break
                k=(dep_id,r["pkg"])
                if k in used: continue
                # oldest released newer ... that lies outside every range of that advisory = closing[0] but must be newer than current (already)
                # also ensure that version is the oldest such overall: closing sorted
                upgrades.append({"deployment_id":dep_id,"package":r["pkg"],"version":closing[0]})
                used.add(k)
            c.execute("INSERT INTO plans VALUES(?,?,?)",(d,slots,json.dumps(upgrades)))
            set_maxday(c,body["day"])
            return 201,{"plan":{"day":d,"slots":slots,"upgrades":upgrades}}
        s,o,_=with_idem(c,caller,key,path,raw,fn); return s,o

    if method=="GET" and path=="/summary":
        if kind!="ops": E403()
        d=get_maxday(c)
        rows=c.execute("SELECT * FROM exposures").fetchall()
        risk=0; overdue=0; exploited_open=0
        for r in rows:
            dep=c.execute("SELECT * FROM deployments WHERE deployment_id=?",(r["deployment_id"],)).fetchone()
            adv=c.execute("SELECT * FROM advisories WHERE advisory_id=?",(r["advisory_id"],)).fetchone()
            risk+=weight(c,r,dep,adv,d)
            if d>r["fix_by"]: overdue+=1
            if adv["exploited_day"] is not None: exploited_open+=1
        return 200,{"day":d,"open_exposures":len(rows),"overdue":overdue,"exploited_open":exploited_open,"risk":risk}

    E404()

def parse_json(raw):
    if not raw: E422("empty body")
    try: return json.loads(raw.decode('utf-8'))
    except Exception: E422("malformed json")

class H(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def do_GET(self): self._handle()
    def do_POST(self): self._handle()
    def do_PUT(self): self._handle()
    def do_DELETE(self): self._handle()
    def do_PATCH(self): self._handle()
    def _handle(self):
        parsed=urlparse(self.path)
        query=parse_qs(parsed.query)
        length=int(self.headers.get("Content-Length") or 0)
        raw=self.rfile.read(length) if length>0 else b''
        headers={k.lower():v for k,v in self.headers.items()}
        with LOCK:
            c=DB
            try:
                c.execute("BEGIN IMMEDIATE")
                status,obj=handle(parsed.path,parsed.query,query,headers,raw) if False else handle(parsed.path,parsed.path,query,headers,raw)
                # handle signature: (method,path,query,headers,raw) -- we passed wrong first arg below fix in wrapper
                c.execute("COMMIT")
            except Err as e:
                # with_idem may have inserted refusal record; commit it if transaction active
                try: c.execute("COMMIT")
                except: 
                    try: c.execute("ROLLBACK")
                    except: pass
                status=e.status; obj={"error":{"code":e.code,"message":e.msg}}
            except Exception as e:
                try: c.execute("ROLLBACK")
                except: pass
                status=500; obj={"error":{"code":"internal","message":str(e)}}
        body=b'' if obj is None or status==204 else json.dumps(obj).encode()
        # Fix: handle() first arg is method; above call bug handled by monkey? see below
        self.send_response(status)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(body)))
        self.end_headers()
        if body: self.wfile.write(body)

# Monkey-fix _handle method argument: rewrite handle call correctly by wrapping original handle
_orig_handle=handle
def _fixed(method,path,query,headers,raw):
    return _orig_handle(method,path,query,headers,raw)
# Patch H._handle to pass method correctly
def _handle2(self):
    parsed=urlparse(self.path)
    query=parse_qs(parsed.query)
    length=int(self.headers.get("Content-Length") or 0)
    raw=self.rfile.read(length) if length>0 else b''
    headers={k.lower():v for k,v in self.headers.items()}
    with LOCK:
        c=DB
        try:
            c.execute("BEGIN IMMEDIATE")
            status,obj=_orig_handle(self.command,parsed.path,query,headers,raw)
            c.execute("COMMIT")
        except Err as e:
            try: c.execute("COMMIT")
            except:
                try: c.execute("ROLLBACK")
                except: pass
            status=e.status; obj={"error":{"code":e.code,"message":e.msg}}
        except Exception as e:
            try: c.execute("ROLLBACK")
            except: pass
            status=500; obj={"error":{"code":"internal","message":str(e)}}
    body=b'' if obj is None or status==204 else json.dumps(obj).encode()
    self.send_response(status)
    self.send_header("Content-Type","application/json")
    self.send_header("Content-Length",str(len(body)))
    self.end_headers()
    if body: self.wfile.write(body)
H._handle=_handle2

if __name__=="__main__":
    port=int(os.environ.get("PORT","8000"))
    ThreadingHTTPServer(("0.0.0.0",port),H).serve_forever()
