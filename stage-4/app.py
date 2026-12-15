import json, os, re, sqlite3, threading, hashlib, copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

DB_PATH = os.environ.get("STATE_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "state.db"))
LOCK = threading.RLock()
VER_RE = re.compile(r'^(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})$')
PKG_RE = re.compile(r'^[a-z0-9][a-z0-9-]{0,63}$')
ID_RE = re.compile(r'^[A-Za-z0-9_.:-]{1,64}$')

ECOS=("plain","wren","heron","crane")
_N=r"(?:0|[1-9][0-9]{0,8})"
_WREN_RE=re.compile(rf"({_N})\.({_N})\.({_N})(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?")
_HERON_RE=re.compile(rf"(?:({_N})!)?({_N}(?:\.{_N}){{0,4}})(?:(a|b|rc)({_N})|\.(post|dev)({_N}))?")
_CRANE_RE=re.compile(rf"(?:({_N}):)?([0-9][0-9A-Za-z.+~]*)(?:-([0-9A-Za-z.+~]+))?")
_HRANK={"dev":0,"a":1,"b":2,"rc":3,None:4,"post":5}
def _cw(ch): return {"~":-1,".":300,"+":301}.get(ch,ord(ch))
def _cpart(text):
    runs=[((*map(_cw,letters),0),int(digits or 0)) for letters,digits in re.findall(r"([^0-9]*)([0-9]*)",text) if letters or digits]
    return (*runs,((0,),0))
def vorder(eco,v):
    if eco=="plain":
        if not VER_RE.match(v): raise ValueError(v)
        return tuple(int(x) for x in v.split('.'))
    if eco=="wren":
        m=_WREN_RE.fullmatch(v)
        if not m: raise ValueError(v)
        core=tuple(int(n) for n in m.groups()[:3])
        if m[4] is None: return (core,1,())
        ids=[]
        for i in m[4].split("."):
            if i.isdigit():
                if not re.fullmatch(_N,i): raise ValueError(v)
                ids.append((1,int(i)))
            else: ids.append((0,i))
        return (core,0,tuple(ids))
    if eco=="heron":
        m=_HERON_RE.fullmatch(v)
        if not m: raise ValueError(v)
        epoch,release,pre,pre_n,other,other_n=m.groups()
        nums=[int(n) for n in release.split(".")]
        while nums and nums[-1]==0: nums.pop()
        kind,n=(pre,pre_n) if pre else (other,other_n)
        return (int(epoch or 0),tuple(nums),_HRANK[kind],int(n or 0))
    if eco=="crane":
        m=_CRANE_RE.fullmatch(v)
        if not m or re.search(r"[0-9]{10}",v): raise ValueError(v)
        epoch,up,rev=m.groups()
        return (int(epoch or 0),_cpart(up),_cpart(rev or "0"))
    raise ValueError(eco)
def valid_version(v,eco="plain"):
    if not isinstance(v,str) or len(v)>64 or not v.isascii() or eco not in ECOS: return False
    try: vorder(eco,v); return True
    except Exception: return False
def vtuple(v,eco="plain"): return vorder(eco,v)
def eco_of(body):
    e=body.get("ecosystem","plain")
    if e not in ECOS: E422("ecosystem")
    return e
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


DASHBOARD_HTML = """<!DOCTYPE html><html><head><meta charset='utf-8'><title>Exposure Dashboard</title></head><body>
<h1>Exposure Dashboard</h1>
<label>Ops token <input data-testid='dashboard-token' id='tok' type='password'></label>
<button data-testid='dashboard-open' id='openBtn'>Open</button>
<button data-testid='dashboard-refresh' id='refreshBtn'>Refresh</button>
<div data-testid='dashboard-error' id='err' style='display:none;color:red'></div>
<div id='fleet' style='display:none'>
<div>Day: <span data-testid='summary-day'></span></div>
<div>Open exposures: <span data-testid='summary-open-exposures'></span></div>
<div>Overdue: <span data-testid='summary-overdue'></span></div>
<div>Exploited open: <span data-testid='summary-exploited-open'></span></div>
<div>Risk: <span data-testid='summary-risk'></span></div>
<label>Ecosystem <select data-testid='exposures-ecosystem' id='ecoSel'>
<option value=''></option><option value='plain'>plain</option><option value='wren'>wren</option><option value='heron'>heron</option><option value='crane'>crane</option>
</select></label>
<div data-testid='exposures' id='rows'></div>
</div>
<script>
async function load(){
  const tok=document.getElementById('tok').value;
  const eco=document.getElementById('ecoSel').value;
  const err=document.getElementById('err'); const fleet=document.getElementById('fleet');
  try{
    const sr=await fetch('/summary',{headers:{'Authorization':'Bearer '+tok}});
    if(sr.status!==200) throw new Error('not ops token');
    const s=await sr.json();
    let url='/exposures?limit=50'+(eco?('&ecosystem='+encodeURIComponent(eco)):'');
    const er=await fetch(url,{headers:{'Authorization':'Bearer '+tok}});
    if(er.status!==200) throw new Error('not ops token');
    const data=await er.json();
    document.querySelector('[data-testid=summary-day]').textContent=s.day;
    document.querySelector('[data-testid=summary-open-exposures]').textContent=s.open_exposures;
    document.querySelector('[data-testid=summary-overdue]').textContent=s.overdue;
    document.querySelector('[data-testid=summary-exploited-open]').textContent=s.exploited_open;
    document.querySelector('[data-testid=summary-risk]').textContent=s.risk;
    const rows=document.getElementById('rows'); rows.innerHTML='';
    for(const e of data.exposures){
      const row=document.createElement('div');
      row.setAttribute('data-testid','exposure-'+e.deployment_id+'/'+e.advisory_id);
      const pk=document.createElement('span'); pk.setAttribute('data-testid','exposure-'+e.deployment_id+'/'+e.advisory_id+'-package'); pk.textContent=e.ecosystem+' '+e.package;
      const ver=document.createElement('span'); ver.setAttribute('data-testid','exposure-'+e.deployment_id+'/'+e.advisory_id+'-version'); ver.textContent=e.version;
      const due=document.createElement('span'); due.setAttribute('data-testid','exposure-'+e.deployment_id+'/'+e.advisory_id+'-due'); due.textContent=e.fix_by;
      const st=document.createElement('span'); st.setAttribute('data-testid','exposure-'+e.deployment_id+'/'+e.advisory_id+'-state'); st.textContent=e.exploited?'exploited':(e.overdue?'overdue':'open');
      row.append(pk,document.createTextNode(' '),ver,document.createTextNode(' '),due,document.createTextNode(' '),st);
      rows.appendChild(row);
    }
    err.style.display='none'; fleet.style.display='block';
  }catch(ex){
    err.textContent='Error: token is not the ops token'; err.style.display='block'; fleet.style.display='none';
  }
}
document.getElementById('openBtn').addEventListener('click',load);
document.getElementById('refreshBtn').addEventListener('click',load);
document.getElementById('ecoSel').addEventListener('change',load);
</script></body></html>"""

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
CREATE TABLE IF NOT EXISTS changes(deployment_id TEXT NOT NULL, day INTEGER NOT NULL, criticality INTEGER, windows TEXT, rseq INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS releases(eco TEXT NOT NULL, pkg TEXT NOT NULL, version TEXT NOT NULL, day INTEGER NOT NULL, requires TEXT NOT NULL DEFAULT '[]', PRIMARY KEY(eco,pkg,version));
CREATE TABLE IF NOT EXISTS scan_history(deployment_id TEXT NOT NULL, day INTEGER NOT NULL, seq INTEGER NOT NULL, packages TEXT NOT NULL, rseq INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS adv_revisions(advisory_id TEXT NOT NULL, day INTEGER NOT NULL, rseq INTEGER NOT NULL, ranges TEXT NOT NULL, severity INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS adv_withdrawals(advisory_id TEXT NOT NULL, day INTEGER NOT NULL, rseq INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS acceptances(deployment_id TEXT NOT NULL, advisory_id TEXT NOT NULL, frm INTEGER NOT NULL, until INTEGER NOT NULL, rseq INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS req_log(rseq INTEGER PRIMARY KEY, day INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS yanks(eco TEXT NOT NULL, pkg TEXT NOT NULL, version TEXT NOT NULL, day INTEGER NOT NULL, PRIMARY KEY(eco,pkg,version));
CREATE TABLE IF NOT EXISTS freezes(deployment_id TEXT NOT NULL, frm INTEGER NOT NULL, until INTEGER NOT NULL, day INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS advisories(advisory_id TEXT PRIMARY KEY, eco TEXT NOT NULL, pkg TEXT NOT NULL, ranges TEXT NOT NULL, severity INTEGER NOT NULL, likelihood INTEGER NOT NULL, published_day INTEGER NOT NULL, exploited_day INTEGER, amended_day INTEGER, withdrawn_day INTEGER, exploited_rseq INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS exposures(deployment_id TEXT NOT NULL, advisory_id TEXT NOT NULL, eco TEXT NOT NULL, pkg TEXT NOT NULL, version TEXT NOT NULL, opened_day INTEGER NOT NULL, fix_by INTEGER NOT NULL, PRIMARY KEY(deployment_id,advisory_id));
CREATE TABLE IF NOT EXISTS plans(day INTEGER PRIMARY KEY, slots INTEGER NOT NULL, upgrades TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS idem(caller TEXT NOT NULL, key TEXT NOT NULL, path TEXT NOT NULL, body TEXT NOT NULL, status INTEGER NOT NULL, resp TEXT NOT NULL, PRIMARY KEY(caller,key));
""")
    return c
_CACHE={"epoch":0,"key":None,"data":None}
_CUR={"rseq":0}
def bump_cache_epoch():
    _CACHE["epoch"]+=1; _CACHE["key"]=None; _CACHE["data"]=None
def alloc_rseq(c):
    r=c.execute("SELECT v FROM meta WHERE k='req_counter'").fetchone()
    n=int(r["v"])+1 if r else 1
    if r: c.execute("UPDATE meta SET v=? WHERE k='req_counter'",(str(n),))
    else: c.execute("INSERT INTO meta(k,v) VALUES('req_counter',?)",(str(n),))
    return n
def cur_rseq(c):
    r=c.execute("SELECT v FROM meta WHERE k='req_counter'").fetchone()
    return int(r["v"]) if r else 0
DB=connect()

def get_maxday(c):
    r=c.execute("SELECT v FROM meta WHERE k='max_day'").fetchone()
    return int(r["v"]) if r else 0
def set_maxday(c,d):
    if d>get_maxday(c): c.execute("INSERT INTO meta(k,v) VALUES('max_day',?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",(str(d),))

def in_range(v,rng,eco="plain"):
    if rng.get("introduced") is not None and vorder(eco,v)<vorder(eco,rng["introduced"]): return False
    if rng.get("fixed") is not None and not (vorder(eco,v)<vorder(eco,rng["fixed"])): return False
    return True

def fix_by(opened,sev):
    return opened + (7 if sev>=90 else 30 if sev>=70 else 90 if sev>=40 else 180)

def dep_obj(c,row):
    did=row["deployment_id"]
    s=c.execute("SELECT * FROM scan_history WHERE deployment_id=? ORDER BY day DESC,seq DESC,rseq DESC LIMIT 1",(did,)).fetchone()
    if s:
        pkgs=[{"ecosystem":e.get("ecosystem","plain"),"package":e["package"],"version":e["version"]} for e in json.loads(s["packages"])]
        pkgs.sort(key=lambda x:(x["ecosystem"],x["package"]))
        mx=c.execute("SELECT MAX(day) m FROM scan_history WHERE deployment_id=?",(did,)).fetchone()["m"]
        lsd=mx
    else:
        pkgs=[]; lsd=None
    return {"deployment_id":did,"team_id":row["team_id"],"criticality":row["criticality"],
            "windows":json.loads(row["windows"]),"packages":pkgs,"last_scan_day":lsd}

def find_release(c,eco,pkg,ver):
    o=vorder(eco,ver)
    for r in c.execute("SELECT * FROM releases WHERE eco=? AND pkg=?",(eco,pkg)).fetchall():
        if vorder(eco,r["version"])==o: return r
    return None
def is_yanked(c,eco,pkg,ver):
    o=vorder(eco,ver)
    return any(vorder(eco,r["version"])==o for r in c.execute("SELECT * FROM yanks WHERE eco=? AND pkg=?",(eco,pkg)).fetchall())

def requires_of(c,eco,pkg,ver):
    rel=find_release(c,eco,pkg,ver)
    if not rel: return []
    try: req=json.loads(rel["requires"]) if "requires" in rel.keys() else []
    except Exception: req=[]
    return [(eco,r["package"],r["range"]) for r in req]
def via_map(c,running):
    # running: {(eco,pkg):version}
    edges={k:[d for d in requires_of(c,k[0],k[1],v) if d[:2] in running] for k,v in running.items()}
    # requires_of returns (eco,dep_pkg,range); edge key:
    edges={k:[(d[0],d[1]) for d in requires_of(c,k[0],k[1],v) if (d[0],d[1]) in running] for k,v in running.items()}
    required={d for found in edges.values() for d in found}
    via={k:set() for k in running}
    for top in sorted(set(running)-required):
        seen=set(); stack=[top]
        while stack:
            k=stack.pop()
            if k not in seen:
                seen.add(k); via[k].add(k[1] if k==top else top[1]); stack.extend(edges[k])
    return {k:sorted(v) for k,v in via.items()}
def get_floor(c):
    r=c.execute("SELECT v FROM meta WHERE k='floor_day'").fetchone()
    return int(r["v"]) if r else 0
def init_settings(c):
    r=c.execute("SELECT v FROM meta WHERE k='init_settings'").fetchone()
    return json.loads(r["v"]) if r else {}
def settings_changes(c,dep_id,d,cutoff=None):
    init=init_settings(c).get(dep_id)
    dep=c.execute("SELECT * FROM deployments WHERE deployment_id=?",(dep_id,)).fetchone()
    if init is None: crit,win=dep["criticality"],json.loads(dep["windows"])
    else: crit,win=init[0],list(init[1])
    q="SELECT rowid,* FROM changes WHERE deployment_id=? AND day<=?"
    args=[dep_id,d]
    if cutoff is not None: q+=" AND rseq<?"; args.append(cutoff)
    q+=" ORDER BY day,rowid"
    for ch in c.execute(q,tuple(args)).fetchall():
        if ch["criticality"] is not None: crit=ch["criticality"]
        if ch["windows"] is not None: win=json.loads(ch["windows"])
    return crit,win
def settings_at(c,dep_id,d,cutoff=None):
    return settings_changes(c,dep_id,d,cutoff)
def running_at(c,dep_id,d):
    r=c.execute("SELECT * FROM scan_history WHERE deployment_id=? AND day<=? ORDER BY day DESC,rseq DESC LIMIT 1",(dep_id,d)).fetchone()
    if not r: return {},None
    return {(e.get("ecosystem","plain"),e["package"]):e["version"] for e in json.loads(r["packages"])}, r["day"]
def replay_records(c,cutoff=None):
    cache_key=(_CACHE["epoch"],cur_rseq(c),cutoff)
    if _CACHE["key"]==cache_key and _CACHE["data"] is not None: return _CACHE["data"]
    advs={r["advisory_id"]:r for r in c.execute("SELECT * FROM advisories").fetchall()}
    by_key={}
    for a in advs.values(): by_key.setdefault((a["eco"],a["pkg"]),[]).append(a["advisory_id"])
    revs={}
    for r in c.execute("SELECT * FROM adv_revisions ORDER BY day,rseq").fetchall():
        if cutoff is not None and r["rseq"]>=cutoff: continue
        revs.setdefault(r["advisory_id"],[]).append((r["day"],r["rseq"],json.loads(r["ranges"]),r["severity"]))
    gone={}
    for r in c.execute("SELECT * FROM adv_withdrawals ORDER BY day,rseq").fetchall():
        if cutoff is not None and r["rseq"]>=cutoff: continue
        gone[r["advisory_id"]]=(r["day"],r["rseq"])
    def covering(aid,at):
        if aid in gone and gone[aid]<=at: return None
        lst=[x for x in revs.get(aid,[]) if (x[0],x[1])<=at]
        return lst[-1][2:] if lst else None
    scans_by_dep={}
    ever={}
    for s in c.execute("SELECT * FROM scan_history ORDER BY day,rseq").fetchall():
        if cutoff is not None and s["rseq"]>=cutoff: continue
        scans_by_dep.setdefault(s["deployment_id"],[]).append(s)
        pkgs={(e.get("ecosystem","plain"),e["package"]):e["version"] for e in json.loads(s["packages"])}
        ever.setdefault(s["deployment_id"],set()).update(pkgs.keys())
    result={}
    for dep_id,scans in scans_by_dep.items():
        moments=[(s["day"],s["rseq"],"scan",s) for s in scans]
        for k in ever.get(dep_id,()):
            for aid in by_key.get(k,()):
                for (rd,rs,ranges,sev) in revs.get(aid,[]): moments.append((rd,rs,"adv",aid))
                if aid in gone: moments.append((gone[aid][0],gone[aid][1],"adv",aid))
        moments.sort(key=lambda m:(m[0],m[1]))
        live_running={}; held={}; made=[]; via={}
        for day,seq,kind,obj in moments:
            if kind=="scan":
                live_running={(e.get("ecosystem","plain"),e["package"]):e["version"] for e in json.loads(obj["packages"])}
                via=via_map(c,live_running)
                check=set()
                for k in live_running: check.update(by_key.get(k,()))
                check|=set(held.keys())
            else:
                check={obj}
            for aid in sorted(check):
                a=advs.get(aid)
                if a is None: continue
                k=(a["eco"],a["pkg"]); v=live_running.get(k); then=covering(aid,(day,seq))
                rec=held.get(aid)
                if v is None or then is None or not any(in_range(v,rng,k[0]) for rng in then[0]):
                    if rec is not None: rec["closed"]=day; del held[aid]
                    continue
                if rec is None:
                    rec={"advisory_id":aid,"eco":k[0],"pkg":k[1],"opened_day":day,"closed":None,"changes":[]}
                    held[aid]=rec; made.append(rec)
                change=[day,v,via.get(k,[])]
                if rec["changes"] and rec["changes"][-1][0]==day: rec["changes"].pop()
                if not rec["changes"] or rec["changes"][-1][1:]!=change[1:]: rec["changes"].append(change)
        result[dep_id]=made
    _CACHE["key"]=cache_key; _CACHE["data"]=result
    return result

def severity_on(c,aid,d,cutoff=None):
    best=None
    for r in c.execute("SELECT * FROM adv_revisions WHERE advisory_id=? AND day<=? ORDER BY day,rseq",(aid,d)).fetchall():
        if cutoff is not None and r["rseq"]>=cutoff: continue
        best=r["severity"]
    if best is None:
        a=c.execute("SELECT severity FROM advisories WHERE advisory_id=?",(aid,)).fetchone()
        return a["severity"] if a else 0
    return best

def accepted_until(c,dep_id,aid,d,cutoff=None):
    best=None
    q="SELECT MAX(until) m FROM acceptances WHERE deployment_id=? AND advisory_id=? AND frm<=? AND until>=?"
    args=[dep_id,aid,d,d]
    if cutoff is not None: q+=" AND rseq<?"; args.append(cutoff)
    r=c.execute(q,tuple(args)).fetchone()
    return r["m"] if r and r["m"] is not None else None

def rows_at(c,d,cutoff=None):
    records=replay_records(c,cutoff)
    out=[]
    for dep_id in sorted(records.keys()):
        for rec in records[dep_id]:
            if rec["opened_day"]<=d and (rec["closed"] is None or rec["closed"]>d):
                changes=[ch for ch in rec["changes"] if ch[0]<=d]
                if not changes: continue
                _,v,via=changes[-1]
                adv=c.execute("SELECT * FROM advisories WHERE advisory_id=?",(rec["advisory_id"],)).fetchone()
                sev=severity_on(c,rec["advisory_id"],d,cutoff)
                due=fix_by(rec["opened_day"],sev)
                until=accepted_until(c,dep_id,rec["advisory_id"],d,cutoff)
                expl=False
                if adv["exploited_day"] is not None and adv["exploited_day"]<=d:
                    expl=True
                    if cutoff is not None and adv["exploited_rseq"]>=cutoff: expl=False
                out.append({"deployment_id":dep_id,"advisory_id":rec["advisory_id"],"ecosystem":rec["eco"],"package":rec["pkg"],"version":v,"via":via,"opened_day":rec["opened_day"],"fix_by":due,"exploited":expl,"overdue":(d>due and until is None),"accepted_until":until,"_severity":sev})
    out.sort(key=lambda r:(r["deployment_id"],r["advisory_id"]))
    return out

def exposures_at(c,d):
    advs={r["advisory_id"]:r for r in c.execute("SELECT * FROM advisories WHERE advisory_id=? AND published_day<=?",(None,d)).fetchall()}
    return rows_at(c,d),advs,{}

def adv_obj(r):
    if r is None: return None
    return {"advisory_id":r["advisory_id"],"ecosystem":r["eco"] if "eco" in r.keys() else "plain","package":r["pkg"],"ranges":json.loads(r["ranges"]),"severity":r["severity"],"likelihood":r["likelihood"],"published_day":r["published_day"],"exploited_day":r["exploited_day"],"amended_day":r["amended_day"] if "amended_day" in r.keys() else None,"withdrawn_day":r["withdrawn_day"] if "withdrawn_day" in r.keys() else None}

def recompute_exposures(c, deployment_id, day):
    dep=c.execute("SELECT * FROM deployments WHERE deployment_id=?",(deployment_id,)).fetchone()
    pkgs={(p.get("ecosystem","plain"),p["package"]):p["version"] for p in json.loads(dep["packages"])}
    holding={}
    for a in c.execute("SELECT * FROM advisories").fetchall():
        k=(a["eco"],a["pkg"])
        if k in pkgs and any(in_range(pkgs[k],r,a["eco"]) for r in json.loads(a["ranges"])):
            holding[a["advisory_id"]]=(a,pkgs[k])
    open_rows={r["advisory_id"]:r for r in c.execute("SELECT * FROM exposures WHERE deployment_id=?",(deployment_id,)).fetchall()}
    for aid,row in open_rows.items():
        if aid not in holding:
            c.execute("DELETE FROM exposures WHERE deployment_id=? AND advisory_id=?",(deployment_id,aid))
        else:
            c.execute("UPDATE exposures SET version=?,pkg=?,eco=? WHERE deployment_id=? AND advisory_id=?",(holding[aid][1],holding[aid][0]["pkg"],holding[aid][0]["eco"],deployment_id,aid))
    for aid,(a,ver) in holding.items():
        if aid not in open_rows:
            c.execute("INSERT INTO exposures(deployment_id,advisory_id,eco,pkg,version,opened_day,fix_by) VALUES(?,?,?,?,?,?,?)",(deployment_id,aid,a["eco"],a["pkg"],ver,day,fix_by(day,a["severity"])))

def recompute_for_new_advisory(c, adv_row, day):
    ranges=json.loads(adv_row["ranges"]); eco=adv_row["eco"]
    for dep in c.execute("SELECT * FROM deployments").fetchall():
        pkgs={(p.get("ecosystem","plain"),p["package"]):p["version"] for p in json.loads(dep["packages"])}
        k=(eco,adv_row["pkg"])
        if k in pkgs and any(in_range(pkgs[k],r,eco) for r in ranges):
            c.execute("INSERT OR IGNORE INTO exposures(deployment_id,advisory_id,eco,pkg,version,opened_day,fix_by) VALUES(?,?,?,?,?,?,?)",(dep["deployment_id"],adv_row["advisory_id"],eco,adv_row["pkg"],pkgs[k],day,fix_by(day,adv_row["severity"])))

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
    for tbl in ["tokens","token_history","teams","deployments","changes","releases","yanks","freezes","advisories","exposures","plans","idem","scan_history","adv_revisions","adv_withdrawals","acceptances","req_log"]:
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
        c.execute("INSERT INTO deployments(deployment_id,team_id,criticality,windows,last_scan_day,packages) VALUES(?,?,?,?,NULL,'[]')",(d["deployment_id"],d["team_id"],d["criticality"],json.dumps(list(d["windows"]))))
    c.execute("UPDATE meta SET v=? WHERE k='init_crit'",(json.dumps(init),))
    c.execute("INSERT INTO meta(k,v) VALUES('floor_day','0')")
    c.execute("INSERT INTO meta(k,v) VALUES('req_counter','0')")
    bump_cache_epoch()
    c.execute("INSERT INTO meta(k,v) VALUES('init_settings',?)",(json.dumps({d["deployment_id"]:[d["criticality"],list(d["windows"])] for d in deps}),))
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
    st["yanks"]=[dict(r) for r in c.execute("SELECT * FROM yanks ORDER BY eco,pkg,version").fetchall()]
    st["freezes"]=[dict(r) for r in c.execute("SELECT * FROM freezes ORDER BY deployment_id,frm,until,day").fetchall()]
    st["scan_history"]=[dict(r) for r in c.execute("SELECT * FROM scan_history ORDER BY deployment_id,day,seq").fetchall()]
    st["floor_day"]=get_floor(c)
    st["init_settings"]=init_settings(c)
    st["adv_revisions"]=[dict(r) for r in c.execute("SELECT * FROM adv_revisions ORDER BY advisory_id,day,rseq").fetchall()]
    st["adv_withdrawals"]=[dict(r) for r in c.execute("SELECT * FROM adv_withdrawals ORDER BY advisory_id,day,rseq").fetchall()]
    st["acceptances"]=[dict(r) for r in c.execute("SELECT * FROM acceptances ORDER BY deployment_id,advisory_id,frm").fetchall()]
    st["req_log"]=[dict(r) for r in c.execute("SELECT * FROM req_log ORDER BY rseq").fetchall()]
    r=c.execute("SELECT v FROM meta WHERE k='init_crit'").fetchone()
    st["init_crit"]=json.loads(r["v"]) if r else {}
    return st

def h_import(c, body):
    if not isinstance(body,dict) or set(body.keys())!={"format","state","checksum"}: E422()
    if body["format"] not in ("exposure-stage1-v1","exposure-stage2-v1","exposure-stage3-v1","exposure-stage4-v1"): E422()
    st=body["state"]
    if not isinstance(st,dict): E422()
    canon=json.dumps(st,sort_keys=True,separators=(',',':'))
    if hashlib.sha256(canon.encode()).hexdigest()!=body["checksum"]: E422("checksum")
    v1 = body["format"]=="exposure-stage1-v1"
    v3 = body["format"] in ("exposure-stage3-v1","exposure-stage4-v1")
    v4 = body["format"]=="exposure-stage4-v1"
    need=["max_day","tokens","token_history","teams","deployments","changes","releases","advisories","exposures","plans","idem","init_crit"] + ([] if v1 else ["yanks","freezes"]) + (["scan_history","floor_day","init_settings"] if v3 else []) + (["adv_revisions","adv_withdrawals","acceptances","req_log"] if v4 else [])
    if set(st.keys())!=set(need): E422()
    if not is_int(st["max_day"]) or st["max_day"]<0: E422()
    for k in need[1:]:
        if k=="floor_day": continue
        if not isinstance(st[k],(list,dict)): E422()
    try:
        # normalize v1 -> v2 shapes
        def norm_pkgs(raw):
            out=[]
            for e in json.loads(raw):
                e=dict(e); e.setdefault("ecosystem","plain"); out.append(e)
            out.sort(key=lambda x:(x.get("ecosystem","plain"),x["package"]))
            return json.dumps(out)
        for tbl in ["tokens","token_history","teams","deployments","changes","releases","yanks","freezes","advisories","exposures","plans","idem","scan_history","adv_revisions","adv_withdrawals","acceptances","req_log"]:
            c.execute(f"DELETE FROM {tbl}")
        c.execute("DELETE FROM meta")
        c.execute("INSERT INTO meta(k,v) VALUES('max_day',?)",(str(st["max_day"]),))
        c.execute("INSERT INTO meta(k,v) VALUES('init_crit',?)",(json.dumps(st["init_crit"]),))
        for r in st["tokens"]: c.execute("INSERT INTO tokens(token,caller) VALUES(?,?)",(r["token"],r["caller"]))
        for tk in st["token_history"]: c.execute("INSERT INTO token_history(token) VALUES(?)",(tk,))
        for tk in st["teams"]: c.execute("INSERT INTO teams(team_id) VALUES(?)",(tk,))
        for r in st["deployments"]: c.execute("INSERT INTO deployments VALUES(?,?,?,?,?,?)",(r["deployment_id"],r["team_id"],r["criticality"],r["windows"],r["last_scan_day"],norm_pkgs(r["packages"])))
        for r in st["changes"]: c.execute("INSERT INTO changes(deployment_id,day,criticality,windows,rseq) VALUES(?,?,?,?,?)",(r["deployment_id"],r["day"],r["criticality"],r["windows"],r.get("rseq",0)))
        for r in st["releases"]:
            eco=r.get("eco","plain"); c.execute("INSERT INTO releases VALUES(?,?,?,?,?)",(eco,r["pkg"],r["version"],r["day"],json.dumps(r.get("requires",[]))))
        for r in st.get("yanks",[]): c.execute("INSERT INTO yanks VALUES(?,?,?,?)",(r["eco"],r["pkg"],r["version"],r["day"]))
        for r in st.get("freezes",[]): c.execute("INSERT INTO freezes VALUES(?,?,?,?)",(r["deployment_id"],r["frm"],r["until"],r["day"]))
        for r in st["advisories"]:
            eco=r.get("eco","plain"); c.execute("INSERT INTO advisories(advisory_id,eco,pkg,ranges,severity,likelihood,published_day,exploited_day,amended_day,withdrawn_day,exploited_rseq) VALUES(?,?,?,?,?,?,?,?,?,?,?)",(r["advisory_id"],eco,r["pkg"],r["ranges"],r["severity"],r["likelihood"],r["published_day"],r["exploited_day"],r.get("amended_day"),r.get("withdrawn_day"),r.get("exploited_rseq",0)))
        adv_eco={r["advisory_id"]:r.get("eco","plain") for r in st["advisories"]}
        for r in st["exposures"]:
            eco=r.get("eco",adv_eco.get(r["advisory_id"],"plain")); c.execute("INSERT INTO exposures VALUES(?,?,?,?,?,?,?)",(r["deployment_id"],r["advisory_id"],eco,r["pkg"],r["version"],r["opened_day"],r["fix_by"]))
        for r in st["plans"]:
            up=json.loads(r["upgrades"])
            for u in up: u.setdefault("ecosystem","plain")
            c.execute("INSERT INTO plans VALUES(?,?,?)",(r["day"],r["slots"],json.dumps(up)))
        for r in st["idem"]: c.execute("INSERT INTO idem VALUES(?,?,?,?,?,?)",(r["caller"],r["key"],r["path"],r["body"],r["status"],r["resp"]))
        if v3:
            c.execute("INSERT INTO meta(k,v) VALUES('floor_day',?)",(str(st["floor_day"]),))
            c.execute("INSERT INTO meta(k,v) VALUES('init_settings',?)",(json.dumps(st["init_settings"]),))
            for r in st["scan_history"]: c.execute("INSERT INTO scan_history(deployment_id,day,seq,packages,rseq) VALUES(?,?,?,?,?)",(r["deployment_id"],r["day"],r["seq"],r["packages"],r.get("rseq",0)))
        else:
            floor=st["max_day"]
            c.execute("INSERT INTO meta(k,v) VALUES('floor_day',?)",(str(floor),))
            inits={}
            for r in st["deployments"]:
                inits[r["deployment_id"]]=[r["criticality"],json.loads(r["windows"])]
                if r["last_scan_day"] is not None:
                    c.execute("INSERT INTO scan_history VALUES(?,?,0,?)",(r["deployment_id"],r["last_scan_day"],norm_pkgs(r["packages"])))
                # synthesized settings change at floor so settings_at(floor) = imported current
                c.execute("INSERT INTO changes(deployment_id,day,criticality,windows) VALUES(?,?,?,?)",(r["deployment_id"],floor,r["criticality"],r["windows"]))
            c.execute("INSERT INTO meta(k,v) VALUES('init_settings',?)",(json.dumps(inits),))
        # revisions for all imports
        if v4:
            for r in st["adv_revisions"]: c.execute("INSERT INTO adv_revisions VALUES(?,?,?,?,?)",(r["advisory_id"],r["day"],r["rseq"],r["ranges"],r["severity"]))
            for r in st["adv_withdrawals"]: c.execute("INSERT INTO adv_withdrawals VALUES(?,?,?)",(r["advisory_id"],r["day"],r["rseq"]))
            for r in st["acceptances"]: c.execute("INSERT INTO acceptances VALUES(?,?,?,?,?)",(r["deployment_id"],r["advisory_id"],r["frm"],r["until"],r["rseq"]))
            for r in st["req_log"]: c.execute("INSERT INTO req_log VALUES(?,?)",(r["rseq"],r["day"]))
            mx=max([r["rseq"] for r in st["req_log"]],default=cur_rseq(c))
            c.execute("INSERT INTO meta(k,v) VALUES('req_counter',?)",(str(mx),))
        else:
            for r in st["advisories"]:
                c.execute("INSERT INTO adv_revisions VALUES(?,?,?,?,?)",(r["advisory_id"],r["published_day"],0,r["ranges"],r["severity"]))
            c.execute("INSERT INTO meta(k,v) VALUES('req_counter','0')")
        bump_cache_epoch()
    except Err: raise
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
    _CUR["rseq"]=alloc_rseq(c)
    try:
        status,obj = fn()
    except Err as e:
        # store refusal (except 401/403 shouldn't happen due auth earlier; still store? spec includes refusals)
        resp_obj={"error":{"code":e.code,"message":e.msg}}
        c.execute("INSERT INTO idem(caller,key,path,body,status,resp) VALUES(?,?,?,?,?,?)",(caller,key,path,canon,e.status,json.dumps(resp_obj)))
        raise
    resp_text=json.dumps(obj) if obj is not None else ""
    try: _sday=json.loads(body_text).get("day")
    except Exception: _sday=None
    if is_int(_sday) and status<300: c.execute("INSERT OR IGNORE INTO req_log(rseq,day) VALUES(?,?)",(_CUR["rseq"],_sday))
    c.execute("INSERT INTO idem(caller,key,path,body,status,resp) VALUES(?,?,?,?,?,?)",(caller,key,path,canon,status,resp_text))
    return status,obj,False

def store_idem_error(c,caller,key,path,raw,e):
    pass

# Main dispatch returns (status,obj)
def parse_known(c,query,as_of):
    if "known" not in query: return None
    if as_of is None: E422("known without as_of")
    rawv=query["known"][0]
    if not re.fullmatch(r"[0-9]+",rawv): E422("known")
    k=int(rawv)
    if k<as_of or k>get_maxday(c) or k<get_floor(c): E422("known out of range")
    r=c.execute("SELECT MIN(rseq) m FROM req_log WHERE day>?",(k,)).fetchone()
    return r["m"] if r and r["m"] is not None else None

def pub_row(r):
    return {"deployment_id":r["deployment_id"],"advisory_id":r["advisory_id"],"ecosystem":r["ecosystem"],"package":r["package"],"version":r["version"],"via":r["via"],"opened_day":r["opened_day"],"fix_by":r["fix_by"],"exploited":r["exploited"],"overdue":r["overdue"],"accepted_until":r["accepted_until"]}

def parse_asof(c,query):
    rawv=query["as_of"][0]
    if not re.fullmatch(r"[0-9]+",rawv): E422("as_of")
    d=int(rawv)
    if d>get_maxday(c) or d<get_floor(c): E422("as_of out of range")
    return d

def handle(method, path, query, headers, raw):
    # returns tuple; raises Err
    c=DB
    # health
    if path=="/health" and method=="GET": return 200,{"status":"ok"}
    if path=="/dashboard" and method=="GET": return 200,{"__html__":DASHBOARD_HTML}
    if path.startswith("/_test/"):
        if method=="POST" and path=="/_test/reset":
            body=parse_json(raw)
            return h_reset(c,body)
        if method=="GET" and path=="/_test/export":
            st=export_state(c)
            canon=json.dumps(st,sort_keys=True,separators=(',',':'))
            return 200,{"format":"exposure-stage4-v1","state":st,"checksum":hashlib.sha256(canon.encode()).hexdigest()}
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
        body=body_json(); check_obj(body,{"ecosystem","package","version","day","requires"},{"package","version","day"})
        eco=eco_of(body)
        if not valid_pkg(body["package"]): E422()
        if not valid_version(body["version"],eco): E422()
        reqs=body.get("requires",[])
        if not isinstance(reqs,list) or len(reqs)>10: E422()
        seen_req=set(); norm_reqs=[]
        for r in reqs:
            if not isinstance(r,dict) or set(r.keys())!={"package","range"}: E422()
            if not valid_pkg(r["package"]) or r["package"]==body["package"]: E422()
            if r["package"] in seen_req: E422()
            seen_req.add(r["package"])
            rng=r["range"]
            if not isinstance(rng,dict) or set(rng.keys())!={"introduced","fixed"}: E422()
            for f in ("introduced","fixed"):
                if rng[f] is not None and not valid_version(rng[f],eco): E422()
            if rng["introduced"] is not None and rng["fixed"] is not None and not (vorder(eco,rng["introduced"])<vorder(eco,rng["fixed"])): E422()
            norm_reqs.append({"package":r["package"],"range":{"introduced":rng["introduced"],"fixed":rng["fixed"]}})
        check_day(body); key=idem_key()
        def fn():
            stale_check(c,body["day"])
            if find_release(c,eco,body["package"],body["version"]): E409("already_released")
            c.execute("INSERT INTO releases VALUES(?,?,?,?,?)",(eco,body["package"],body["version"],body["day"],json.dumps(norm_reqs)))
            set_maxday(c,body["day"])
            return 201,{"release":{"ecosystem":eco,"package":body["package"],"version":body["version"],"day":body["day"],"requires":norm_reqs}}
        s,o,_=with_idem(c,caller,key,path,raw,fn); return s,o

    if method=="POST" and path=="/yanks":
        if kind!="feed": E403()
        body=body_json(); check_obj(body,{"ecosystem","package","version","day"},{"package","version","day"})
        eco=eco_of(body)
        if not valid_pkg(body["package"]): E422()
        if not valid_version(body["version"],eco): E422()
        check_day(body); key=idem_key()
        def fn():
            stale_check(c,body["day"])
            rel=find_release(c,eco,body["package"],body["version"])
            if not rel: E409("unknown_release")
            if is_yanked(c,eco,body["package"],rel["version"]): E409("already_yanked")
            c.execute("INSERT INTO yanks VALUES(?,?,?,?)",(eco,body["package"],rel["version"],body["day"]))
            set_maxday(c,body["day"])
            return 200,{"yank":{"ecosystem":eco,"package":body["package"],"version":rel["version"],"day":body["day"]}}
        s,o,_=with_idem(c,caller,key,path,raw,fn); return s,o

    if method=="POST" and path=="/freezes":
        if kind not in ("team","ops"): E403()
        body=body_json(); check_obj(body,{"deployment_id","from","until","day"},{"deployment_id","from","until","day"})
        if not valid_id(body["deployment_id"]): E422()
        check_day(body)
        if not is_int(body["from"]) or not is_int(body["until"]) or body["from"]<body["day"] or body["until"]<body["from"]: E422()
        key=idem_key()
        def fn():
            stale_check(c,body["day"])
            dep=c.execute("SELECT * FROM deployments WHERE deployment_id=?",(body["deployment_id"],)).fetchone()
            if not dep: E404()
            if kind=="team" and caller!="team:"+dep["team_id"]: E404()
            c.execute("INSERT INTO freezes VALUES(?,?,?,?)",(body["deployment_id"],body["from"],body["until"],body["day"]))
            set_maxday(c,body["day"])
            return 201,{"freeze":{"deployment_id":body["deployment_id"],"from":body["from"],"until":body["until"],"day":body["day"]}}
        s,o,_=with_idem(c,caller,key,path,raw,fn); return s,o

    if method=="POST" and path=="/advisories":
        if kind!="feed": E403()
        body=body_json(); check_obj(body,{"advisory_id","ecosystem","package","ranges","severity","likelihood","day"},{"advisory_id","package","ranges","severity","likelihood","day"})
        eco=eco_of(body)
        if not valid_id(body["advisory_id"]): E422()
        if not valid_pkg(body["package"]): E422()
        if not isinstance(body["ranges"],list) or not (1<=len(body["ranges"])<=10): E422()
        for r in body["ranges"]:
            if not isinstance(r,dict) or set(r.keys())!={"introduced","fixed"}: E422()
            for f in ("introduced","fixed"):
                if r[f] is not None and not valid_version(r[f],eco): E422()
            if r["introduced"] is not None and r["fixed"] is not None and not (vorder(eco,r["introduced"])<vorder(eco,r["fixed"])): E422()
        if not is_int(body["severity"]) or not (0<=body["severity"]<=100): E422()
        if not is_int(body["likelihood"]) or not (0<=body["likelihood"]<=1000): E422()
        check_day(body); key=idem_key()
        def fn():
            stale_check(c,body["day"])
            if c.execute("SELECT 1 FROM advisories WHERE advisory_id=?",(body["advisory_id"],)).fetchone(): E409("already_exists")
            c.execute("INSERT INTO advisories(advisory_id,eco,pkg,ranges,severity,likelihood,published_day,exploited_day) VALUES(?,?,?,?,?,?,?,NULL)",(body["advisory_id"],eco,body["package"],json.dumps(body["ranges"]),body["severity"],body["likelihood"],body["day"]))
            c.execute("INSERT INTO adv_revisions VALUES(?,?,?,?,?)",(body["advisory_id"],body["day"],_CUR["rseq"],json.dumps(body["ranges"]),body["severity"]))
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
        body=body_json(); check_obj(body,{"day","since"},{"day"}); check_day(body)
        if "since" in body and (not is_int(body["since"]) or body["since"]<0 or body["since"]>body["day"]): E422("since")
        key=idem_key()
        def fn():
            stale_check(c,body["day"])
            r=c.execute("SELECT * FROM advisories WHERE advisory_id=?",(parts[1],)).fetchone()
            if r["withdrawn_day"] is not None: E409("withdrawn")
            if r["exploited_day"] is not None: E409("already_exploited")
            since=body.get("since",body["day"])
            if since<r["published_day"]: E409("before_publication")
            c.execute("UPDATE advisories SET exploited_day=?,exploited_rseq=? WHERE advisory_id=?",(since,_CUR["rseq"],parts[1]))
            set_maxday(c,body["day"])
            r=c.execute("SELECT * FROM advisories WHERE advisory_id=?",(parts[1],)).fetchone()
            return 200,{"advisory":adv_obj(r)}
        s,o,_=with_idem(c,caller,key,path,raw,fn); return s,o

    if method=="POST" and len(parts)==3 and parts[0]=="advisories" and parts[2]=="amendments":
        if kind!="feed": E403()
        row=c.execute("SELECT * FROM advisories WHERE advisory_id=?",(parts[1],)).fetchone()
        if not row: E404()
        body=body_json(); check_obj(body,{"day","ranges","severity"},{"day"})
        if "ranges" not in body and "severity" not in body: E422()
        eco=row["eco"]
        if "ranges" in body:
            if not isinstance(body["ranges"],list) or not (1<=len(body["ranges"])<=10): E422()
            for r in body["ranges"]:
                if not isinstance(r,dict) or set(r.keys())!={"introduced","fixed"}: E422()
                for f in ("introduced","fixed"):
                    if r[f] is not None and not valid_version(r[f],eco): E422()
                if r["introduced"] is not None and r["fixed"] is not None and not (vorder(eco,r["introduced"])<vorder(eco,r["fixed"])): E422()
        if "severity" in body and (not is_int(body["severity"]) or not (0<=body["severity"]<=100)): E422()
        check_day(body); key=idem_key()
        def fn():
            stale_check(c,body["day"])
            r=c.execute("SELECT * FROM advisories WHERE advisory_id=?",(parts[1],)).fetchone()
            if r["withdrawn_day"] is not None: E409("withdrawn")
            new_ranges=body["ranges"] if "ranges" in body else json.loads(r["ranges"])
            new_sev=body["severity"] if "severity" in body else r["severity"]
            c.execute("UPDATE advisories SET ranges=?,severity=?,amended_day=? WHERE advisory_id=?",(json.dumps(new_ranges),new_sev,body["day"],parts[1]))
            c.execute("INSERT INTO adv_revisions VALUES(?,?,?,?,?)",(parts[1],body["day"],_CUR["rseq"],json.dumps(new_ranges),new_sev))
            set_maxday(c,body["day"])
            r=c.execute("SELECT * FROM advisories WHERE advisory_id=?",(parts[1],)).fetchone()
            return 200,{"advisory":adv_obj(r)}
        s,o,_=with_idem(c,caller,key,path,raw,fn); return s,o

    if method=="POST" and len(parts)==3 and parts[0]=="advisories" and parts[2]=="withdrawal":
        if kind!="feed": E403()
        row=c.execute("SELECT * FROM advisories WHERE advisory_id=?",(parts[1],)).fetchone()
        if not row: E404()
        body=body_json(); check_obj(body,{"day"},{"day"}); check_day(body); key=idem_key()
        def fn():
            stale_check(c,body["day"])
            r=c.execute("SELECT * FROM advisories WHERE advisory_id=?",(parts[1],)).fetchone()
            if r["withdrawn_day"] is not None: E409("withdrawn")
            c.execute("UPDATE advisories SET withdrawn_day=? WHERE advisory_id=?",(body["day"],parts[1]))
            c.execute("INSERT INTO adv_withdrawals VALUES(?,?,?)",(parts[1],body["day"],_CUR["rseq"]))
            set_maxday(c,body["day"])
            r=c.execute("SELECT * FROM advisories WHERE advisory_id=?",(parts[1],)).fetchone()
            return 200,{"advisory":adv_obj(r)}
        s,o,_=with_idem(c,caller,key,path,raw,fn); return s,o

    if method=="POST" and path=="/acceptances":
        if kind not in ("team","ops"): E403()
        body=body_json(); check_obj(body,{"deployment_id","advisory_id","until","day"},{"deployment_id","advisory_id","until","day"})
        if not valid_id(body["deployment_id"]) or not valid_id(body["advisory_id"]): E422()
        check_day(body)
        if not is_int(body["until"]) or body["until"]<body["day"]: E422()
        key=idem_key()
        def fn():
            stale_check(c,body["day"])
            dep=c.execute("SELECT * FROM deployments WHERE deployment_id=?",(body["deployment_id"],)).fetchone()
            if not dep: E404()
            if kind=="team" and caller!="team:"+dep["team_id"]: E404()
            open_rows=[r for r in rows_at(c,body["day"]) if r["deployment_id"]==body["deployment_id"] and r["advisory_id"]==body["advisory_id"]]
            if not open_rows: E409("not_exposed")
            c.execute("INSERT INTO acceptances VALUES(?,?,?,?,?)",(body["deployment_id"],body["advisory_id"],body["day"],body["until"],_CUR["rseq"]))
            set_maxday(c,body["day"])
            return 201,{"acceptance":{"deployment_id":body["deployment_id"],"advisory_id":body["advisory_id"],"from":body["day"],"until":body["until"]}}
        s,o,_=with_idem(c,caller,key,path,raw,fn); return s,o

    if method=="POST" and len(parts)==3 and parts[0]=="deployments" and parts[2]=="scans":
        if kind!="scanner": E403()
        dep=c.execute("SELECT * FROM deployments WHERE deployment_id=?",(parts[1],)).fetchone()
        if not dep: E404()
        body=body_json(); check_obj(body,{"day","packages"},{"day","packages"}); check_day(body)
        if not isinstance(body["packages"],list): E422()
        seen=set(); norm=[]
        for p in body["packages"]:
            if not isinstance(p,dict) or set(p.keys())-{"ecosystem","package","version"} or not {"package","version"}<=set(p.keys()): E422()
            eco=eco_of(p)
            if not valid_pkg(p["package"]) or not valid_version(p["version"],eco): E422()
            k=(eco,p["package"])
            if k in seen: E422("duplicate package")
            seen.add(k); norm.append({"ecosystem":eco,"package":p["package"],"version":p["version"]})
        key=idem_key()
        def fn():
            if body["day"]<get_maxday(c)-14 or body["day"]<get_floor(c): E409("stale_time")
            for e in norm:
                if not find_release(c,e["ecosystem"],e["package"],e["version"]): E409("unknown_release")
            pkgs=sorted(norm,key=lambda x:(x["ecosystem"],x["package"]))
            c.execute("UPDATE deployments SET packages=?,last_scan_day=? WHERE deployment_id=?",(json.dumps(pkgs),body["day"],parts[1]))
            seq=c.execute("SELECT COUNT(*) n FROM scan_history WHERE deployment_id=?",(parts[1],)).fetchone()["n"]
            c.execute("INSERT INTO scan_history VALUES(?,?,?,?)",(parts[1],body["day"],seq,json.dumps(pkgs))) if False else c.execute("INSERT INTO scan_history(deployment_id,day,seq,packages,rseq) VALUES(?,?,?,?,?)",(parts[1],body["day"],seq,json.dumps(pkgs),_CUR["rseq"]))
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
            nw=list(body["windows"]) if "windows" in body else json.loads(row["windows"])
            c.execute("UPDATE deployments SET criticality=?,windows=? WHERE deployment_id=?",(nc,json.dumps(nw),parts[1]))
            c.execute("INSERT INTO changes(deployment_id,day,criticality,windows,rseq) VALUES(?,?,?,?,?)",(parts[1],body["day"],body.get("criticality"),json.dumps(list(body["windows"])) if "windows" in body else None,_CUR["rseq"]))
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
        if "as_of" in query:
            for k in query.keys():
                if k!="as_of": E422("query")
            d=parse_asof(c,query)
            crit,win=settings_at(c,parts[1],d)
            running,lsd=running_at(c,parts[1],d)
            pkgs=[{"ecosystem":e,"package":pk,"version":v} for (e,pk),v in sorted(running.items())]
            return 200,{"deployment":{"deployment_id":dep["deployment_id"],"team_id":dep["team_id"],"criticality":crit,"windows":win,"packages":pkgs,"last_scan_day":lsd}}
        elif query: E422("query")
        return 200,{"deployment":dep_obj(c,dep)}

    if method=="GET" and path=="/exposures":
        if kind not in ("team","ops"): E403()
        for k in query.keys():
            if k not in ("deployment_id","limit","after","ecosystem","as_of","known"): E422("query")
        limit=100
        if "limit" in query:
            try: limit=int(query["limit"][0])
            except: E422()
            if not re.match(r'^-?\d+$',query["limit"][0]): E422()
            if limit<1 or limit>500: E422()
        after=None
        if "after" in query:
            a=query["after"][0]
            if a.count("/")!=1: E422()
            d1,a1=a.split("/")
            if not d1 or not a1: E422()
            after=(d1,a1)
        eco_filter=None
        if "ecosystem" in query:
            eco_filter=query["ecosystem"][0]
            if eco_filter not in ECOS: E422("ecosystem")
        as_of=None
        if "as_of" in query: as_of=parse_asof(c,query)
        cutoff=parse_known(c,query,as_of)
        dep_filter=None
        if "deployment_id" in query:
            dep_filter=query["deployment_id"][0]
            dep=c.execute("SELECT * FROM deployments WHERE deployment_id=?",(dep_filter,)).fetchone()
            if not dep: E404()
            if kind=="team" and caller!="team:"+dep["team_id"]: E404()
        D=as_of if as_of is not None else get_maxday(c)
        rows=rows_at(c,D,cutoff)
        out=[]
        for r in rows:
            dep=c.execute("SELECT * FROM deployments WHERE deployment_id=?",(r["deployment_id"],)).fetchone()
            if kind=="team" and caller!="team:"+dep["team_id"]: continue
            if dep_filter and r["deployment_id"]!=dep_filter: continue
            if eco_filter and r["ecosystem"]!=eco_filter: continue
            if after and not ((r["deployment_id"],r["advisory_id"])>after): continue
            out.append(pub_row(r))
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
            frozen={r["deployment_id"] for r in c.execute("SELECT deployment_id FROM freezes WHERE frm<=? AND until>=?",(d,d)).fetchall()}
            # per-deployment running + helpers
            dep_rows={r["deployment_id"]:r for r in c.execute("SELECT * FROM deployments").fetchall()}
            running_of={}
            for did,row in dep_rows.items():
                rr,_lsd=running_at(c,did,get_maxday(c))
                running_of[did]=rr
            def targets_of(k):
                eco,pkg=k
                return [rel["version"] for rel in c.execute("SELECT * FROM releases WHERE eco=? AND pkg=?",(eco,pkg)).fetchall() if not is_yanked(c,eco,pkg,rel["version"])]
            def broken(dep_id,ups):
                running=dict(running_of[dep_id]); moved=set()
                for u in ups:
                    if u["deployment_id"]==dep_id:
                        running[(u["ecosystem"],u["package"])]=u["version"]; moved.add((u["ecosystem"],u["package"]))
                for k,v in running.items():
                    for dep_k in requires_of(c,k[0],k[1],v):
                        dk=(dep_k[0],dep_k[1]); rng=dep_k[2]
                        if (k in moved or dk in moved) and not (dk in running and in_range(running[dk],rng,dk[0])):
                            return (k,dk,rng)
                return None
            def slot_cost(ups):
                grouped={(u["ecosystem"],u["package"],vorder(u["ecosystem"],u["version"])) for u in ups if u["ecosystem"]!="plain"}
                return len(grouped)+sum(1 for u in ups if u["ecosystem"]=="plain")
            # ranked closeable exposures
            cands=[]
            for r in rows_at(c,d):
                if r["accepted_until"] is not None: continue
                dep=dep_rows[r["deployment_id"]]
                if d%7 not in json.loads(dep["windows"]): continue
                if r["deployment_id"] in frozen: continue
                adv=c.execute("SELECT * FROM advisories WHERE advisory_id=?",(r["advisory_id"],)).fetchone()
                eco=r["ecosystem"]; k=(eco,r["package"])
                closing_orders=sorted({vorder(eco,v) for v in targets_of(k) if vorder(eco,v)>vorder(eco,r["version"]) and not any(in_range(v,rng,eco) for rng in json.loads(adv["ranges"]))})
                if not closing_orders: continue
                relmap={vorder(eco,rel["version"]):rel["version"] for rel in c.execute("SELECT * FROM releases WHERE eco=? AND pkg=?",(eco,r["package"])).fetchall()}
                crit=dep["criticality"]
                w=crit*r["_severity"]*(10 if r["exploited"] else 1)*(5 if d>r["fix_by"] else 1)
                # cand row shim for weight()/search: use dict-like with eco/pkg/version
                shim={"deployment_id":r["deployment_id"],"advisory_id":r["advisory_id"],"eco":eco,"pkg":r["package"],"version":r["version"],"opened_day":r["opened_day"],"fix_by":r["fix_by"]}
                cands.append({"dep":r["deployment_id"],"adv":r["advisory_id"],"row":shim,"dep_row":dep,"adv_row":adv,"eco":eco,"pkg":r["package"],"closing":closing_orders,"relmap":relmap,"w":w})
            cands.sort(key=lambda x:(-x["w"],x["dep"],x["adv"]))
            upgrades=[]; used=set()
            # bundle search (world-style DFS), defined inline in loop below
            def search_bundle(cand):
                dep_id=cand["dep"]; tk=(cand["eco"],cand["pkg"])
                base=list(upgrades); seen=set()
                def newer_list(k):
                    if (dep_id,k[0],k[1]) in used: return []
                    if k not in running_of[dep_id]: return []
                    cur=running_of[dep_id][k]
                    return sorted({vorder(k[0],v) for v in targets_of(k) if vorder(k[0],v)>vorder(k[0],cur)})
                def rel_text(k,o):
                    return next(rel["version"] for rel in c.execute("SELECT * FROM releases WHERE eco=? AND pkg=?",k).fetchall() if vorder(k[0],rel["version"])==o)
                def search(chosen):
                    # chosen: dict key->order
                    fs=frozenset(chosen.items())
                    if fs in seen: return None
                    seen.add(fs)
                    extra=[{"deployment_id":dep_id,"ecosystem":k[0],"package":k[1],"version":rel_text(k,o)} for k,o in chosen.items()]
                    if slot_cost(base+extra)>slots: return None
                    prob=broken(dep_id,base+extra)
                    if prob is None: return extra
                    holder,dk,rng=prob
                    opts=[]
                    if dk not in chosen:
                        for o in newer_list(dk):
                            v=rel_text(dk,o)
                            if in_range(v,rng,dk[0]): opts.append((dk,o))
                    if holder not in chosen:
                        for o in newer_list(holder): opts.append((holder,o))
                    for k2,o2 in opts:
                        found=search({**chosen,k2:o2})
                        if found is not None: return found
                    return None
                if (dep_id,tk[0],tk[1]) in used: return None
                for o in cand["closing"]:
                    found=search({tk:o})
                    if found is not None: return found
                return None
            while True:
                added=False
                # single-upgrade walk
                for cand in cands:
                    k=(cand["dep"],cand["eco"],cand["pkg"])
                    if k in used: continue
                    done=False
                    for o in cand["closing"]:
                        up={"deployment_id":cand["dep"],"ecosystem":cand["eco"],"package":cand["pkg"],"version":cand["relmap"][o]}
                        if slot_cost(upgrades+[up])>slots: continue
                        if broken(cand["dep"],upgrades+[up]) is None:
                            upgrades.append(up); used.add(k); added=True; done=True; break
                    if done: break
                if added: continue
                # bundle step: first candidate a set would close
                bundle=None
                for cand in cands:
                    k=(cand["dep"],cand["eco"],cand["pkg"])
                    # exposure already closed by plan?
                    closed_now=False
                    for u in upgrades:
                        if u["deployment_id"]==cand["dep"] and (u["ecosystem"],u["package"])==(cand["eco"],cand["pkg"]):
                            if not any(in_range(u["version"],rng,cand["eco"]) for rng in json.loads(cand["adv_row"]["ranges"])): closed_now=True
                    if closed_now: continue
                    if (cand["dep"],cand["eco"],cand["pkg"]) in used: continue
                    bundle=search_bundle(cand)
                    if bundle: break
                if not bundle: break
                for u in bundle:
                    upgrades.append(u); used.add((u["deployment_id"],u["ecosystem"],u["package"]))
            c.execute("INSERT INTO plans VALUES(?,?,?)",(d,slots,json.dumps(upgrades)))
            set_maxday(c,body["day"])
            return 201,{"plan":{"day":d,"slots":slots,"upgrades":upgrades}}
        s,o,_=with_idem(c,caller,key,path,raw,fn); return s,o

    if method=="GET" and path=="/summary":
        if kind!="ops": E403()
        for k in query.keys():
            if k not in ("as_of","known"): E422("query")
        as_of=None
        if "as_of" in query: as_of=parse_asof(c,query)
        cutoff=parse_known(c,query,as_of)
        D=as_of if as_of is not None else get_maxday(c)
        rows=rows_at(c,D,cutoff)
        risk=0; overdue=0; exploited_open=0
        for r in rows:
            if r["overdue"]: overdue+=1
            if r["exploited"]: exploited_open+=1
            if r["accepted_until"] is None:
                crit,_w=settings_at(c,r["deployment_id"],D,cutoff)
                risk+=crit*r["_severity"]*(10 if r["exploited"] else 1)*(5 if D>r["fix_by"] else 1)
        return 200,{"day":D,"open_exposures":len(rows),"overdue":overdue,"exploited_open":exploited_open,"risk":risk}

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
    if isinstance(obj,dict) and "__html__" in obj:
        body=obj["__html__"].encode(); ctype="text/html; charset=utf-8"
    else:
        body=b'' if obj is None or status==204 else json.dumps(obj).encode(); ctype="application/json"
    self.send_response(status)
    self.send_header("Content-Type",ctype)
    self.send_header("Content-Length",str(len(body)))
    self.end_headers()
    if body: self.wfile.write(body)
H._handle=_handle2

if __name__=="__main__":
    port=int(os.environ.get("PORT","8000"))
    ThreadingHTTPServer(("0.0.0.0",port),H).serve_forever()
