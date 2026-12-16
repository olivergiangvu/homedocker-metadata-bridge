"""On-demand rating resolver. No stored provider catalog, no writes.
The matching kernel derives from the live whole-show probe. Runtime only
uses a bounded identity projection and returns a rating-only plan.
"""
import collections as C
import copy
import datetime as dt
import json
import logging
import math
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError
from contextlib import closing
import episode_ratings as er

ID=re.compile(r"tt[0-9]{1,16}")
MAX_ROWS=4000
MAX_PROJECTION=2*1024*1024
MAX_BODY=8*1024*1024
# Two active jobs; at most two callers waiting for admission. No executor backlog.
# Existing final-cache single-flight joins identical series requests.
GATE=threading.BoundedSemaphore(2)
WAITERS=threading.BoundedSemaphore(2)
POOL=ThreadPoolExecutor(max_workers=2,thread_name_prefix="rating-resolver")
COOLDOWN={"trakt":0.0,"tmdb":0.0}
COOLDOWN_LOCK=threading.Lock()

def cooling(provider):
    with COOLDOWN_LOCK:
        return time.monotonic()<COOLDOWN[provider]

def cool(provider,seconds):
    with COOLDOWN_LOCK:
        COOLDOWN[provider]=max(COOLDOWN[provider],time.monotonic()+seconds)
LOG=logging.getLogger("provider_ratings")

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

def generation(path):
    s=os.stat(path)
    return (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns)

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
            out.add("INVALID")
        else:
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

def score(value,votes,minimum):
    return float(value) if rated(value) and type(votes) is int and votes>=minimum else None

def rating_plan(meta,sid,rows,tr,tm,minimum=20,*,today=None,imdb_minimum=20):
    """Plan native > IMDb > Trakt > TMDB without requiring an IMDb hit.
    Inputs are already parent-verified season payloads.
    Plans stay in memory; no API calls, metadata writes or approvals here.
    """
    today=today or dt.datetime.now(dt.timezone.utc).date()
    if type(minimum) is not int or minimum<1 or meta.get("id")!=sid or claims(meta,"imdb")!={sid}:
        raise ValueError("invalid rating plan scope")
    vs=meta["videos"]
    if any(len(x)>4000 or any(not isinstance(v,dict) for v in x) for x in (vs,rows,tr,tm)) or any(r.get("parent_id")!=sid for r in rows):
        raise ValueError("snapshot bound/parent")
    # Ignore generic titles in every language supported by the existing
    # resolver's conservative patterns; never match by date alone.
    def named(s):
        k=name(s)
        if not k or not er.title_key(s):
            return ""
        if re.fullmatch(r"(?:épisode|episódio|episodio|odcinek|серия|эпизод|kapitel|capítulo|chapter|part|episode|ep|folge|tập)\s*\d+(?:\s+\d+)?",k):
            return ""
        if re.fullmatch(r"(?:第\s*)?\d+\s*(?:話|话|集|回|화|편)",k) or re.fullmatch(r"[\u4e00-\u9fff]+[一二三四五六七八九十百零]+[話话集回]",k):
            return ""
        return k
    def names(items,title,date):
        return group(items,lambda x:(named(title(x)),date(x)))
    sn=names(vs,lambda v:v.get("title") or v.get("name"),shday)
    tn=names(tr,lambda v:v.get("title"),lambda v:day(v.get("first_aired")))
    mn=names(tm,lambda v:v.get("name"),lambda v:day(v.get("air_date")))
    sp=group(vs,pair); sv=group(vs,lambda v:v.get("id"))
    ti=group(tr,lambda v:num(ids(v).get("trakt")))
    ei=group(tr,lambda v:imdb(ids(v).get("imdb")))
    li=group(tr,lambda v:num(ids(v).get("tmdb")))
    tp=group(tr,lambda v:pair(v,"trakt"))
    mi=group(tm,lambda v:num(v.get("id")))
    mp=group(tm,lambda v:pair(v,"tmdb"))
    ri=group(rows,lambda v:imdb(v.get("episode_id")))
    rp=group(rows,pair)
    # Include conflicting and already-rated source claims in ownership checks.
    si=C.defaultdict(list); sm=C.defaultdict(list)
    for v in vs:
        for x in claims(v,"imdb"): si[x].append(v)
        for x in claims(v,"tmdb"): sm[x].append(v)
    stats=C.Counter()
    proposals=[]
    def direct(e,index,title,date):
        k=(named(title),date)
        return unique(sn,k) if all(k) and unique(index,k) is e else None
    def offer(t,m):
        eid=imdb(ids(t).get("imdb")) if t else None
        mid=num(m.get("id")) if m else num(ids(t).get("tmdb"))
        td=day(t.get("first_aired")) if t else None
        md=day(m.get("air_date")) if m else None
        if t and m and td!=md:
            stats["fallback_provider_date_conflict"]+=1
            return
        d=td if t else md
        if not d or d>=today:
            return
        options=[x for x in (
            direct(t,tn,t.get("title"),td) if t else None,
            direct(m,mn,m.get("name"),md) if m else None,
            unique(si,eid) if eid else None,
            unique(sm,mid) if mid else None) if x is not None]
        if not options:
            return
        v=options[0]
        if m and not t and claims(v,"tmdb")!={mid} and pair(v)!=pair(m,"tmdb"):
            return
        if any(x is not v for x in options) or shday(v)!=d:
            stats["fallback_identity_conflict"]+=1
            return
        ci,cm=claims(v,"imdb"),claims(v,"tmdb")
        if len(ci)>1 or len(cm)>1 or "INVALID" in ci or "INVALID" in cm:
            return
        if (eid and ci and ci!={eid}) or (mid and cm and cm!={mid}):
            stats["fallback_identity_conflict"]+=1
            return
        eid=eid or (next(iter(ci)) if ci else None)
        mid=mid or (next(iter(cm)) if cm else None)
        if eid==sid or (eid and len(si.get(eid,[]))>1) or (mid and len(sm.get(mid,[]))>1):
            return
        p=pair(v); vid=v.get("id")
        if not p or unique(sp,p) is not v or unique(sv,vid) is not v or vid!=f"{sid}:{p[0]}:{p[1]}":
            return
        row=unique(ri,eid)
        local=score(row.get("rating"),row.get("votes"),imdb_minimum) if row and pair(row) and unique(rp,pair(row)) is row and row.get("year")==d.year else None
        trscore=score(t.get("rating"),t.get("votes"),minimum) if t else None
        tmscore=score(m.get("vote_average"),m.get("vote_count"),minimum) if m else None
        proposals.append((vid,eid,mid,num(ids(t).get("trakt")) if t else None,local,trscore,tmscore))
    for t in tr:
        tid=num(ids(t).get("trakt")); eid=imdb(ids(t).get("imdb")); mid=num(ids(t).get("tmdb")); p=pair(t,"trakt")
        if (ids(t).get("imdb") not in (None,"") and not eid) or (ids(t).get("tmdb") not in (None,"") and not mid):
            continue
        if not tid or not p or unique(ti,tid) is not t or unique(tp,p) is not t or (eid and unique(ei,eid) is not t) or (mid and unique(li,mid) is not t):
            continue
        m=unique(mi,mid)
        if mid and len(mi.get(mid,[]))>1:
            continue
        if m and (not pair(m,"tmdb") or unique(mp,pair(m,"tmdb")) is not m):
            continue
        offer(t,m)
    for m in tm:
        mid=num(m.get("id")); p=pair(m,"tmdb")
        # A linked but conflicting Trakt row cannot be bypassed as TMDB-only.
        if mid and p and unique(mi,mid) is m and unique(mp,p) is m and not li.get(mid):
            offer(None,m)
    counts=[C.Counter(x[i] for x in proposals if x[i] is not None) for i in range(4)]
    plan={}
    for vid,eid,mid,tid,local,trscore,tmscore in proposals:
        if any(counts[i][x]!=1 for i,x in enumerate((vid,eid,mid,tid)) if x is not None):
            stats["fallback_duplicate_claim"]+=1
            continue
        v=unique(sv,vid)
        if rated(v.get("rating")) or v.get("available") is False:
            continue
        if local is not None:
            chosen=("imdb",local)
        elif trscore is not None:
            chosen=("trakt",trscore)
        elif tmscore is not None:
            chosen=("tmdb",tmscore)
        else:
            stats["identity_found_no_qualified_rating"]+=1
            continue
        plan[vid]={"rating":chosen[1],"ratingSource":chosen[0]}
        stats["selected_"+chosen[0]]+=1
        if not eid:
            stats["selected_without_imdb_id"]+=1
    stats["total_projected_additions"]=len(plan)
    return stats,plan

def full_trakt_episodes(seasons):
    """Flatten a bounded full,episodes payload; never infer absent fields."""
    if not isinstance(seasons,list) or len(seasons)>128:
        raise ValueError("invalid Trakt season list")
    seen=set()
    episodes=[]
    for season in seasons:
        if not isinstance(season,dict) or type(season.get("number")) is not int or season["number"]<0 or season["number"] in seen:
            raise ValueError("invalid Trakt season number")
        n=season["number"]
        seen.add(n)
        es=season.get("episodes")
        if not isinstance(es,list) or any(not isinstance(e,dict) or e.get("season")!=n or
                not isinstance(e.get("ids"),dict) or "first_aired" not in e or
                "rating" not in e or "votes" not in e for e in es):
            raise ValueError("full episode fields unavailable")
        episodes.extend(es)
        if len(episodes)>4000:
            raise ValueError("episode bound")
    return episodes

def apply_detached(meta,plan):
    """Exercise the response application path, without publishing or mutation."""
    result=copy.deepcopy(meta)
    applied=0
    for v in result["videos"]:
        item=plan.get(v.get("id"))
        if item is None:
            continue
        if rated(v.get("rating")) or v.get("available") is False or set(item)!={"rating","ratingSource"} or not rated(item["rating"]) or item["ratingSource"] not in ("imdb","trakt","tmdb"):
            raise ValueError("unsafe plan")
        v.update(item)
        applied+=1
    if applied!=len(plan):
        raise ValueError("plan count mismatch")
    return result


def projection(meta,sid):
    if not isinstance(meta,dict) or meta.get("id")!=sid or claims(meta,"imdb")!={sid}:
        return None
    vs=meta.get("videos")
    if not isinstance(vs,list) or not 0<len(vs)<=MAX_ROWS:
        return None
    def fields(obj,keys):
        v={}
        for k in keys:
            if k not in obj: continue
            x=obj[k]
            if x is not None and type(x) not in (str,int,float,bool):
                raise ValueError("identity field")
            if isinstance(x,str) and len(x)>1024:
                raise ValueError("identity field size")
            v[k]=x
        if "ids" in obj:
            nested=obj["ids"]
            if nested is not None and not isinstance(nested,dict):
                raise ValueError("identity ids")
            if nested:
                selected={k:nested[k] for k in ("imdb","tmdb") if k in nested}
                v["ids"]=fields(selected,("imdb","tmdb"))
        return v
    keys=("id","_imdbId","imdb_id","imdbId","_tmdbId","tmdb_id","tmdbId")
    result=fields(meta,keys)
    result["videos"]=[fields(v,keys+("season","episode","title","name","released","airDate","available","rating")) for v in vs if isinstance(v,dict)]
    if len(result["videos"])!=len(vs) or len(json.dumps(result,ensure_ascii=False,allow_nan=False).encode())>MAX_PROJECTION:
        return None
    return result

def missing(meta,sid,today,plan=None):
    plan=plan or {}
    vs=meta["videos"]
    pairs=C.Counter(pair(v) for v in vs)
    return [v for v in vs if pair(v) and pairs[pair(v)]==1 and
            v.get("id")==f"{sid}:{pair(v)[0]}:{pair(v)[1]}" and v["id"] not in plan and
            not rated(v.get("rating")) and v.get("available") is not False and
            shday(v) and shday(v)<today]

class Client:
    def __init__(self,trakt_key,tmdb_key,deadline):
        self.trakt_key=trakt_key
        self.tmdb_key=tmdb_key
        self.deadline=deadline
        self.opener=urllib.request.build_opener(NoRedirect)
        self.remaining_bytes=MAX_BODY
        self.calls=0
        self.degraded=False
    def get(self,provider,path):
        if self.calls>=4 or time.monotonic()>=self.deadline or cooling(provider):
            self.degraded=True
            LOG.info("Provider resolver event=budget_or_cooldown provider=%s",provider)
            raise TimeoutError("provider budget")
        h={"Accept":"application/json","Accept-Encoding":"identity","User-Agent":"HomeDocker-Metadata/1.1"}
        if provider=="trakt":
            if not self.trakt_key: raise ValueError("provider disabled")
            url="https://api.trakt.tv"+path
            h.update({"trakt-api-key":self.trakt_key,"trakt-api-version":"2"})
        else:
            if not self.tmdb_key: raise ValueError("provider disabled")
            url="https://api.themoviedb.org/3"+path
            if re.fullmatch(r"[a-fA-F0-9]{32}",self.tmdb_key):
                url+=("&" if "?" in url else "?")+urllib.parse.urlencode({"api_key":self.tmdb_key})
            else:
                h["Authorization"]="Bearer "+self.tmdb_key
        self.calls+=1
        try:
            timeout=min(2.8,max(.05,self.deadline-time.monotonic()))
            with self.opener.open(urllib.request.Request(url,headers=h),timeout=timeout) as res:
                if res.status!=200 or res.geturl()!=url or res.headers.get("Content-Encoding","identity").lower()!="identity":
                    raise ValueError("provider response")
                data=bytearray()
                while True:
                    if time.monotonic()>=self.deadline: raise TimeoutError("provider deadline")
                    chunk=res.read(min(65536,self.remaining_bytes+1))
                    if not chunk: break
                    self.remaining_bytes-=len(chunk)
                    if self.remaining_bytes<0: raise ValueError("provider body bound")
                    data.extend(chunk)
            return json.loads(data)
        except urllib.error.HTTPError as exc:
            self.degraded=True
            LOG.warning("Provider resolver event=http_error provider=%s status=%d",provider,exc.code)
            if exc.code in (401,403): cool(provider,300)
            elif exc.code==429:
                retry=exc.headers.get("Retry-After","60")
                cool(provider,max(60,int(retry) if retry.isascii() and retry.isdigit() and len(retry)<9 else 60))
            else: cool(provider,30)
            raise ValueError("provider HTTP failure") from None
        except Exception as exc:
            self.degraded=True
            LOG.warning("Provider resolver event=request_failed provider=%s kind=%s",provider,type(exc).__name__)
            cool(provider,30)
            raise ValueError("provider unavailable") from None

def resolve(meta,sid,rows,client,today,minimum,imdb_minimum,primary):
    tr=[];seasons=[];mid=None
    if client.trakt_key:
        try:
            show=client.get("trakt","/shows/"+sid)
            si=ids(show)
            if si.get("imdb")!=sid or not num(si.get("trakt")):
                primary.set_result({})
                return {}
            mid=num(si.get("tmdb"))
            cm=claims(meta,"tmdb")
            if len(cm)>1 or "INVALID" in cm or (mid and cm and cm!={mid}):
                primary.set_result({})
                return {}
            seasons=client.get("trakt",f"/shows/{si['trakt']}/seasons?extended=full,episodes")
            tr=full_trakt_episodes(seasons)
        except Exception as exc:
            client.degraded=True
            LOG.warning("Provider resolver event=trakt_resolution_failed kind=%s",type(exc).__name__)
            tr=[];seasons=[];mid=None
    _,plan=rating_plan(meta,sid,rows,tr,[],minimum,today=today,imdb_minimum=imdb_minimum)
    primary.set_result(plan)
    unresolved=missing(meta,sid,today,plan)
    if not unresolved or not client.tmdb_key or client.deadline-time.monotonic()<1.4:
        return plan
    if cooling("tmdb"):
        # Optional provider is unavailable. Preserve the primary result.
        client.degraded=True
        LOG.info("Provider resolver event=tmdb_cooldown_skipped")
        return plan
    # One TMDB season per request, targeted by unresolved airing dates.
    # Numeric season is only a fetch hint, never proof of episode identity.
    try:
        cm=claims(meta,"tmdb")
        if len(cm)>1 or "INVALID" in cm or (mid and cm and cm!={mid}): return plan
        mid=mid or (next(iter(cm)) if cm else None)
        if not num(mid): return plan
        show=client.get("tmdb",f"/tv/{mid}?append_to_response=external_ids&language=en-US")
        if show.get("id")!=mid or show.get("external_ids",{}).get("imdb_id")!=sid: return plan
        ms=show.get("seasons")
        if not isinstance(ms,list) or len(ms)>128: return plan
        byid=group(ms,lambda s:num(s.get("id")))
        bynum=group(ms,lambda s:num(s.get("season_number")))
        dates={shday(v) for v in unresolved}
        if seasons:
            ranked=sorted((sum(day(e.get("first_aired")) in dates for e in s["episodes"]),s["number"]) for s in seasons if num(s["number"]))
            if not ranked or not ranked[-1][0]: return plan
            n=ranked[-1][1]
            sr=next(s for s in seasons if s["number"]==n)
            target=unique(byid,num(ids(sr).get("tmdb"))) or unique(bynum,n)
        else:
            n=C.Counter(pair(v)[0] for v in unresolved).most_common(1)[0][0]
            target=unique(bynum,n)
        if not target or not num(target.get("season_number")): return plan
        n=target["season_number"]
        obj=client.get("tmdb",f"/tv/{mid}/season/{n}?language=en-US")
        if obj.get("id")!=target.get("id") or obj.get("season_number")!=n: return plan
        tm=obj.get("episodes")
        if not isinstance(tm,list) or any(not isinstance(e,dict) or e.get("season_number")!=n or (e.get("show_id") is not None and e["show_id"]!=mid) for e in tm): return plan
        _,combined=rating_plan(meta,sid,rows,tr,tm,minimum,today=today,imdb_minimum=imdb_minimum)
        return combined
    except Exception as exc:
        client.degraded=True
        LOG.warning("Provider resolver event=tmdb_resolution_failed kind=%s",type(exc).__name__)
        return plan

def _job(meta,sid,path,token,today,minimum,imdb_minimum,trakt,tmdb,deadline,primary):
    with closing(er.connect(path)) as db:
        rows=[dict(r) for r in db.execute(
            "SELECT parent_id,episode_id,season,episode,title,original_title,year,rating,votes FROM episodes WHERE parent_id=? LIMIT ?",(sid,MAX_ROWS+1))]
    if len(rows)>MAX_ROWS or generation(path)!=token:
        return {},True
    client=Client(trakt,tmdb,deadline)
    plan=resolve(meta,sid,rows,client,today,minimum,imdb_minimum,primary)
    return plan,client.degraded

def enrich(meta,sid,path,imdb_minimum,*,trakt_key,tmdb_key="",minimum=20,budget=4.0,outcome=None):
    """Keep caller bounded; distinguish a transient miss from a genuine no-match."""
    status=outcome if outcome is not None else {}
    status["retry"]=False
    status["reason"]="disabled"
    if not (trakt_key or tmdb_key) or not imdb(sid):
        return C.Counter()
    handed=False
    acquired=False
    try:
        deadline=time.monotonic()+budget
        today=dt.datetime.now(dt.timezone.utc).date()
        p=projection(meta,sid)
        if not p:
            status.update(reason="projection_rejected")
            LOG.info("Provider resolver event=projection_rejected")
            return C.Counter()
        if not missing(p,sid,today):
            status.update(reason="no_eligible")
            return C.Counter()
        acquired=GATE.acquire(blocking=False)
        if not acquired and WAITERS.acquire(blocking=False):
            try:
                # Wait briefly, within the original caller budget.
                allowance=min(1.2,max(0,deadline-time.monotonic()-1.8))
                if allowance>0:
                    acquired=GATE.acquire(timeout=allowance)
            finally:
                WAITERS.release()
        if not acquired:
            status.update(retry=True,reason="busy")
            LOG.info("Provider resolver event=busy")
            return C.Counter()
        token=generation(path)
        primary=Future()
        f=POOL.submit(_job,p,sid,path,token,today,minimum,imdb_minimum,trakt_key,tmdb_key,deadline-.1,primary)
        handed=True
        f.add_done_callback(lambda _:GATE.release())
        try:
            plan,degraded=f.result(timeout=max(0,deadline-time.monotonic()))
            status.update(retry=degraded,reason="provider_degraded" if degraded else "complete")
        except TimeoutError:
            status.update(retry=True,reason="deadline")
            LOG.info("Provider resolver event=deadline")
            plan=primary.result() if primary.done() else {}
        if generation(path)!=token or dt.datetime.now(dt.timezone.utc).date()!=today or projection(meta,sid)!=p:
            status.update(retry=True,reason="generation_changed")
            return C.Counter()
        if not plan:
            LOG.info("Provider resolver event=%s additions=0",status["reason"])
            return C.Counter()
        byid=group(meta["videos"],lambda v:v.get("id"))
        targets=[]
        for vid,item in plan.items():
            v=unique(byid,vid)
            if v is None or rated(v.get("rating")) or v.get("available") is False or set(item)!={"rating","ratingSource"} or not rated(item["rating"]) or item["ratingSource"] not in ("imdb","trakt","tmdb"):
                status.update(retry=True,reason="plan_rejected")
                return C.Counter()
            targets.append((v,item))
        stats=C.Counter()
        for v,item in targets:
            v.update(item)
            stats[item["ratingSource"]]+=1
        # A useful partial response should not repeatedly reload the whole
        # Trakt show simply because optional TMDB was unavailable.
        if status["retry"]:
            status["retry_ttl"]=60
        return stats
    except Exception as exc:
        status.update(retry=True,reason="exception")
        LOG.warning("Provider resolver event=exception kind=%s",type(exc).__name__)
        return C.Counter()
    finally:
        if acquired and not handed: GATE.release()
