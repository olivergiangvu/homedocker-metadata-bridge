"""Focused on-demand Trakt + TMDB season-batch experiment.
Read-only: local IMDb ratings, no persistent mappings, no runtime changes.
"""
import collections as C
import datetime as dt
import getpass
import hashlib
import json
import math
import re
import subprocess
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

BASE="http://127.0.0.1:18123"
UI="http://127.0.0.1:18124"
CONTAINER="homedocker-metadata-bridge"
BASELINE="d5725082abea7379e5f3a51553f21e7f951af478"
SAMPLES=(("Frieren","tt22248376",(1,2)),
         ("One Piece","tt0388629",(14,15,16,17,18,19)),
         ("Demon Slayer","tt9335498",(1,2,3,4,5)),
         ("Naruto Shippuden","tt0988824",(1,2,3)))
CAP=8*1024*1024
MAX_CALLS=60
ID=re.compile(r"tt[0-9]{1,16}")
TODAY=dt.datetime.now(dt.timezone.utc).date()

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None
OPENER=urllib.request.build_opener(NoRedirect)

def fetch(url,headers=None):
    with OPENER.open(urllib.request.Request(url,headers=headers or {}),timeout=12) as r:
        data=r.read(CAP+1)
    if len(data)>CAP:
        raise ValueError("payload bound")
    return json.loads(data)

def imdb(x):
    return x if isinstance(x,str) and ID.fullmatch(x) else None

def num(x):
    return x if type(x) is int and 0<x<10**12 else None

def ids(v):
    return v.get("ids") if isinstance(v.get("ids"),dict) else {}

def claims(v,key):
    fields={"imdb":("_imdbId","imdb_id","imdbId"),
            "tmdb":("_tmdbId","tmdb_id","tmdbId")}[key]
    values=[ids(v).get(key)]+[v.get(k) for k in fields]
    if key=="imdb" and imdb(v.get("id")):
        values.append(v["id"])
    out=set()
    for x in values:
        if x is None or x=="":
            continue
        y=imdb(x) if key=="imdb" else (num(x) or (num(int(x)) if isinstance(x,str) and x.isdigit() and len(x)<=12 else None))
        if not y:
            return {"INVALID"}
        out.add(y)
    return out

def name(x):
    if not isinstance(x,str) or len(x)>1024:
        return ""
    k=" ".join(re.findall(r"[^\W_]+",unicodedata.normalize("NFKC",x).casefold()))
    if not k or re.fullmatch(r"(?:episode|ep|part|chapter|folge|episodio|tập)?\s*\d+(?:\s+\d+)?",k) or re.fullmatch(r"s\d+\s*e\d+",k):
        return ""
    return k

def day(x):
    if not isinstance(x,str) or len(x)>64:
        return None
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}",x):
            return dt.date.fromisoformat(x)
        d=dt.datetime.fromisoformat(x.replace("Z","+00:00"))
        return d.astimezone(dt.timezone.utc).date() if d.tzinfo else None
    except (ValueError,OverflowError):
        return None

def shday(v):
    d=day(v.get("released") or v.get("airDate"))
    if v.get("released") and v.get("airDate") and day(v["airDate"])!=d:
        return None
    return d

def rated(x):
    try:
        return not isinstance(x,bool) and math.isfinite(float(x)) and 0<float(x)<=10
    except (TypeError,ValueError,OverflowError):
        return False

def pair(v,kind="sh"):
    a,b=(v.get("season_number"),v.get("episode_number")) if kind=="tmdb" else (v.get("season"),v.get("number") if kind=="trakt" else v.get("episode"))
    return (a,b) if num(a) and num(b) else None

def group(xs,key):
    g=C.defaultdict(list)
    for x in xs:
        g[key(x)].append(x)
    return g

def unique(g,k):
    x=g.get(k,[])
    return x[0] if k is not None and len(x)==1 else None

def local_snapshot(sid):
    code="""import json,sqlite3,sys,os
p='/data/imdb-ratings.sqlite'
s=os.stat(p)
db=sqlite3.connect('file:'+p+'?mode=ro&immutable=1',uri=True)
db.row_factory=sqlite3.Row
built=db.execute("SELECT value FROM index_info WHERE key='built_at'").fetchone()[0]
rows=[dict(r) for r in db.execute('SELECT parent_id,episode_id,season,episode,title,original_title,year,rating,votes FROM episodes WHERE parent_id=? LIMIT 4001',(sys.argv[1],))]
db.close()
t=os.stat(p)
a=lambda x:[x.st_dev,x.st_ino,x.st_size,x.st_mtime_ns]
assert a(s)==a(t)
print(json.dumps({'built_at':built,'token':a(t),'rows':rows}))
"""
    raw=subprocess.check_output(["sudo","docker","exec",CONTAINER,"python3","-B","-c",code,sid],timeout=25)
    return json.loads(raw)

def state():
    h=fetch(BASE+"/health")
    s=fetch(BASE+"/ratings/status")
    u=fetch(UI+"/ui/api/sources")
    if h.get("version")!="1.0.3" or s.get("status")!="ready" or s.get("min_votes")!=20 or u.get("pending_restart") or u.get("applying") or u.get("activation_error") or u.get("revision")!=u.get("active_revision"):
        raise ValueError("baseline not settled")
    return (s["built_at"],u["active_revision"])

class API:
    def __init__(self,trakt,tmdb):
        self.trakt=trakt
        self.tmdb=tmdb
        self.v3=bool(re.fullmatch(r"[a-fA-F0-9]{32}",tmdb))
        self.calls=C.Counter()
        self.ms=C.Counter()
    def get(self,provider,path):
        if sum(self.calls.values())>=MAX_CALLS:
            raise ValueError("request budget exhausted")
        headers={"Accept":"application/json","User-Agent":"HomeDocker-Identity-Research/1.1"}
        if provider=="trakt":
            url="https://api.trakt.tv"+path
            headers.update({"trakt-api-key":self.trakt,"trakt-api-version":"2"})
        else:
            url="https://api.themoviedb.org/3"+path
            if self.v3:
                url+=("&" if "?" in url else "?")+urllib.parse.urlencode({"api_key":self.tmdb})
            else:
                headers["Authorization"]="Bearer "+self.tmdb
        self.calls[provider]+=1
        t=time.monotonic()
        try:
            data=fetch(url,headers)
        except urllib.error.HTTPError as e:
            print("API ERROR",provider,path.split("?")[0],e.code,flush=True)
            raise
        elapsed=(time.monotonic()-t)*1000
        self.ms[provider]+=elapsed
        print("API",provider,path.split("?")[0],round(elapsed,1),"ms",flush=True)
        return data

def compare(meta,sid,rows,tr,tm):
    if meta.get("id")!=sid or claims(meta,"imdb")!={sid}:
        raise ValueError("canonical parent")
    vs=meta["videos"]
    if any(len(x)>4000 or any(not isinstance(v,dict) for v in x) for x in (vs,rows,tr,tm)) or any(r.get("parent_id")!=sid for r in rows):
        raise ValueError("snapshot bound/parent")
    by_slot=group(vs,pair)
    by_video=group(vs,lambda v:v.get("id"))
    by_local=group(rows,lambda r:imdb(r.get("episode_id")))
    local_slot=group(rows,pair)
    by_trid=group(tr,lambda e:num(ids(e).get("trakt")))
    by_imdb=group(tr,lambda e:imdb(ids(e).get("imdb")))
    by_link=group(tr,lambda e:num(ids(e).get("tmdb")))
    by_trslot=group(tr,lambda e:pair(e,"trakt"))
    by_tm=group(tm,lambda e:num(e.get("id")))
    by_tmslot=group(tm,lambda e:pair(e,"tmdb"))
    # Uniqueness across all SH episodes, including specials and already rated.
    sh_names=group(vs,lambda v:(name(v.get("title") or v.get("name")),shday(v)))
    sh_dates=group(vs,shday)
    explicit_imdb=group([v for v in vs if len(claims(v,"imdb"))==1],lambda v:next(iter(claims(v,"imdb"))))
    explicit_tmdb=group([v for v in vs if len(claims(v,"tmdb"))==1],lambda v:next(iter(claims(v,"tmdb"))))
    tr_names=group(tr,lambda e:(name(e.get("title")),day(e.get("first_aired"))))
    tm_names=group(tm,lambda e:(name(e.get("name")),day(e.get("air_date"))))
    tr_dates=group(tr,lambda e:day(e.get("first_aired")))
    stats=C.Counter()
    eligible={}
    for v in vs:
        p=pair(v); d=shday(v)
        if p and len(by_slot[p])==1 and d and d<TODAY and v.get("available") is not False and v.get("id")==f"{sid}:{p[0]}:{p[1]}" and not rated(v.get("rating")):
            eligible[v["id"]]=v
    stats["eligible_unrated"]=len(eligible)
    evidence=[]
    for e in tr:
        eid=imdb(ids(e).get("imdb")); tid=num(ids(e).get("trakt")); mid=num(ids(e).get("tmdb")); tp=pair(e,"trakt")
        r=unique(by_local,eid)
        if not eid or eid==sid or not tid or not tp or unique(by_trid,tid) is not e or unique(by_imdb,eid) is not e or unique(by_trslot,tp) is not e or not r or not pair(r) or unique(local_slot,pair(r)) is not r:
            stats["unbound_trakt_or_local"]+=1
            continue
        d=day(e.get("first_aired"))
        if not d or d>=TODAY or r.get("year")!=d.year or type(r.get("votes")) is not int or r["votes"]<20 or not rated(r.get("rating")):
            stats["local_or_airing_ineligible"]+=1
            continue
        tk=name(e.get("title"))
        tv=unique(sh_names,(tk,d)) if tk and unique(tr_names,(tk,d)) is e else None
        m=unique(by_tm,mid) if mid and unique(by_link,mid) is e else None
        if m and (not pair(m,"tmdb") or unique(by_tmslot,pair(m,"tmdb")) is not m):
            m=None
        if m:
            stats["trakt_tmdb_id_join"]+=1
        mk=name(m.get("name")) if m else ""
        md=day(m.get("air_date")) if m else None
        mv=unique(sh_names,(mk,md)) if mk and md==d and unique(tm_names,(mk,md)) is m else None
        # Exact source IDs, when present, can bridge localized titles.
        iv=unique(explicit_imdb,eid)
        xv=unique(explicit_tmdb,mid) if m else None
        options=[v for v in (tv,mv,iv,xv) if v is not None]
        if not options:
            if len(sh_dates.get(d,[]))==1 and len(tr_dates[d])==1:
                stats["date_only_pending"]+=1
            else:
                stats["no_unique_sh_identity"]+=1
            continue
        v=options[0]
        if any(x is not v for x in options) or shday(v)!=d or (claims(v,"imdb") and claims(v,"imdb")!={eid}) or (claims(v,"tmdb") and claims(v,"tmdb")!={mid}) or len(explicit_imdb.get(eid,[]))>1 or (mid and len(explicit_tmdb.get(mid,[]))>1):
            stats["conflict"]+=1
            continue
        vid=v.get("id")
        p=pair(v)
        if not p or vid!=f"{sid}:{p[0]}:{p[1]}" or unique(by_slot,p) is not v or unique(by_video,vid) is not v:
            stats["invalid_sh_slot"]+=1
            continue
        # Reserve already rated matched episodes in the same mapping set.
        evidence.append((vid,eid, bool(m and md==d and (tv is v or mv is v or iv is v or xv is v)),tv is v or iv is v,mv is v, p!=pair(r)))
    vc=C.Counter(x[0] for x in evidence)
    ec=C.Counter(x[1] for x in evidence)
    results={}
    for vid,eid,both,tr_only,tm_title,cross in evidence:
        if vc[vid]!=1 or ec[eid]!=1:
            stats["duplicate_assignment"]+=1
            continue
        if vid not in eligible:
            stats["already_rated_or_unavailable"]+=1
            continue
        if tr_only:
            stats["trakt_only_candidates"]+=1
        if both:
            stats["combined_candidates"]+=1
            if not tr_only:
                stats["incremental_via_tmdb"]+=1
            if cross:
                stats["combined_cross_layout"]+=1
            results[vid]=eid
        elif tr_only:
            stats["trakt_without_tmdb_confirmation"]+=1
    # No score output or real approval. Simulated additions are only a
    # coverage estimate; provider data may share the same upstream origin.
    return stats,results

def run():
    active=subprocess.check_output(["sudo","docker","inspect","--format",'{{index .Config.Labels "org.opencontainers.image.revision"}}',CONTAINER],text=True).strip()
    if active!=BASELINE:
        raise ValueError("active revision")
    initial=state()
    tk=getpass.getpass("Trakt Client ID (hidden): ").strip()
    mk=getpass.getpass("TMDB v3 API key or read token (hidden): ").strip()
    if mk.lower().startswith("bearer "):
        mk=mk[7:].strip()
    if not tk or not mk:
        raise ValueError("credentials required")
    api=API(tk,mk)
    total=C.Counter()
    for label,sid,selected in SAMPLES:
        t=time.monotonic()
        meta=fetch(BASE+"/meta/series/"+sid+".json")["meta"]
        snap=local_snapshot(sid)
        if snap["built_at"]!=initial[0]:
            raise ValueError("DB changed")
        show=api.get("trakt","/shows/"+sid)
        si=ids(show); tid=num(si.get("trakt")); mid=num(si.get("tmdb"))
        if si.get("imdb")!=sid or not tid or not mid:
            print(label,"PARENT UNVERIFIED",flush=True)
            continue
        f=api.get("tmdb","/find/"+sid+"?external_source=imdb_id&language=en-US")
        matches=f.get("tv_results",[])
        if len(matches)!=1 or matches[0].get("id")!=mid:
            print(label,"TMDB PARENT CONFLICT",flush=True)
            continue
        # Get season ID crosswalk; if numbers differ use season IDs, never
        # assume the canonical SH layout equals either provider's layout.
        ts=api.get("trakt",f"/shows/{tid}/seasons?extended=full")
        ms=api.get("tmdb",f"/tv/{mid}?language=en-US").get("seasons",[])
        tmseasons=group(ms,lambda x:num(x.get("id")))
        tmnumbers=group(ms,lambda x:num(x.get("season_number")))
        trseasons=group(ts,lambda x:num(x.get("number")))
        tr=[];tm=[];fetched=set()
        for s in selected:
            sr=unique(trseasons,s)
            if not sr:
                print(label,"missing Trakt season",s,flush=True)
                continue
            rows=api.get("trakt",f"/shows/{tid}/seasons/{s}?extended=full")
            if not isinstance(rows,list) or any(not isinstance(x,dict) or x.get("season")!=s for x in rows):
                raise ValueError("invalid Trakt season")
            tr.extend(rows)
            mr=unique(tmseasons,num(ids(sr).get("tmdb")))
            if not mr:
                # Number is a fetch hint only, never evidence. Exact episode ID
                # join and verified parent still required below.
                mr=unique(tmnumbers,s)
                if mr:
                    print(label,"TMDB same-number fetch hint",s,flush=True)
            n=mr.get("season_number") if mr else None
            if not num(n):
                print(label,"no TMDB season ID crosswalk",s,flush=True)
                continue
            if n in fetched:
                continue
            obj=api.get("tmdb",f"/tv/{mid}/season/{n}?language=en-US")
            if obj.get("id")!=mr["id"] or obj.get("season_number")!=n:
                raise ValueError("TMDB season mismatch")
            eps=obj.get("episodes")
            if not isinstance(eps,list) or any(not isinstance(x,dict) or x.get("season_number")!=n or (x.get("show_id") is not None and x["show_id"]!=mid) for x in eps):
                raise ValueError("invalid TMDB season")
            tm.extend(eps);fetched.add(n)
        st,results=compare(meta,sid,snap["rows"],tr,tm)
        if state()!=initial or local_snapshot(sid)["token"]!=snap["token"] or fetch(BASE+"/meta/series/"+sid+".json")["meta"]!=meta:
            raise ValueError("snapshot changed")
        total.update(st)
        print("RESULT",label,json.dumps(dict(st,series_ms=round((time.monotonic()-t)*1000,1),trakt_rows=len(tr),tmdb_rows=len(tm)),sort_keys=True),flush=True)
    print("SUMMARY",json.dumps(dict(total,api_calls=dict(api.calls),api_ms={k:round(v,1) for k,v in api.ms.items()},ratings_applied=0),sort_keys=True))
    print("READ ONLY: candidate evidence, not production approval.")

if __name__=="__main__":
    try:
        run()
    except (KeyboardInterrupt,EOFError):
        raise SystemExit("Cancelled")
    except Exception as e:
        raise SystemExit("INCOMPLETE: "+type(e).__name__) from None
