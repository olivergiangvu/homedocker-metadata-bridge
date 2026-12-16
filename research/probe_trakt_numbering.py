"""Read-only, bounded experiment. No persistence, production integration or account access."""
import datetime as dt
import getpass
import json
import re
import subprocess
import time
import unicodedata
import urllib.error
import urllib.request
from collections import Counter

SID = "tt0388629"
SEASONS = (16, 17, 18, 19)
BASE = "http://127.0.0.1:18123"
CONTAINER = "homedocker-metadata-bridge"
TODAY = dt.datetime.now(dt.timezone.utc).date()

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

opener = urllib.request.build_opener(NoRedirect)

def fetch(url, headers=None):
    from urllib.parse import urlsplit
    u = urlsplit(url)
    provider = {"api.trakt.tv": "Trakt", "api.themoviedb.org": "TMDB"}.get(u.hostname, "Local")
    start = time.monotonic()
    try:
        with opener.open(urllib.request.Request(url, headers=headers or {}), timeout=12) as resp:
            data = resp.read(8*1024*1024+1)
            if len(data)>8*1024*1024:
                raise ValueError("response exceeds 8 MiB")
            payload = json.loads(data)
            ms = round((time.monotonic()-start)*1000,1)
            if provider != "Local":
                print("API", provider, u.path, "HTTP", resp.status, "ms", ms, flush=True)
            return payload, ms
    except urllib.error.HTTPError as exc:
        # Never print headers, credential values, query strings or raw error bodies.
        print("API ERROR", provider, u.path, "HTTP", exc.code, flush=True)
        raise


def title(value):
    return " ".join(re.findall(r"[^\W_]+",unicodedata.normalize("NFKC",str(value or "")).casefold()))

def pair(v):
    s,e=v.get("season"),v.get("episode",v.get("number"))
    if type(s) is int and type(e) is int and s>0 and e>0:
        return s,e
    return None

def released(v):
    try:
        return v.get("available") is not False and dt.date.fromisoformat(str(v.get("released") or v.get("airDate"))[:10])<=TODAY
    except ValueError:
        return False

def local_rows(sid):
    # Only the public title ID enters this subprocess. API key never passed.
    code = """import sqlite3,json,sys
db=sqlite3.connect('file:/data/imdb-ratings.sqlite?mode=ro&immutable=1',uri=True)
db.row_factory=sqlite3.Row
print(json.dumps([dict(r) for r in db.execute('SELECT episode_id,season,episode,title,original_title,year,rating,votes FROM episodes WHERE parent_id=? LIMIT 20001',(sys.argv[1],))]))
db.close()
"""
    raw=subprocess.check_output(["sudo","docker","exec",CONTAINER,"python3","-B","-c",code,sid],timeout=20)
    return json.loads(raw)


def group(items, key):
    result = {}
    for item in items:
        if isinstance(item, dict):
            result.setdefault(key(item), []).append(item)
    return result

def distribution(items):
    out = Counter()
    for v in items:
        if isinstance(v, dict):
            s = v.get("season")
            out[str(s)] += 1
    return dict(out)

def day(value):
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except ValueError:
        return None

def delta(a,b):
    a,b=day(a),day(b)
    return (b-a).days if a and b else None

def idnum(value):
    return str(value) if str(value).isdigit() and int(value)>0 else None


def run():
    health,_=fetch(BASE+"/health")
    status,_=fetch(BASE+"/ratings/status")
    if health.get("version")!="1.0.3" or status.get("status")!="ready" or status.get("min_votes")!=20:
        raise SystemExit("Expected v1.0.3 and ready 20-vote index")
    meta=fetch(BASE+"/meta/series/"+SID+".json")[0]["meta"]
    if meta.get("id")!=SID:
        raise SystemExit("Unexpected canonical parent")
    videos=[v for v in meta.get("videos",[]) if isinstance(v,dict) and pair(v)]
    rows=local_rows(SID)
    if not rows or len(rows)>20000 or len(videos)>20000:
        raise SystemExit("Missing or oversized input")
    sh=group(videos,pair)
    local=group(rows,pair)
    by_id=group(rows,lambda v:v.get("episode_id"))
    if any(len(v)!=1 for v in sh.values()) or any(not p or p[0]!=1 or len(v)!=1 for p,v in local.items()):
        raise SystemExit("Local layout changed or ambiguous")
    ordered=sorted(sh)
    ordinal={p:i for i,p in enumerate(ordered,1)}
    for s in {p[0] for p in ordered}:
        ns=[p[1] for p in ordered if p[0]==s]
        if ns!=list(range(1,len(ns)+1)):
            raise SystemExit("Noncontiguous SH numbering; review")
    tk=getpass.getpass("Own Trakt Client ID (hidden): ").strip()
    if not tk:
        raise SystemExit("No credential")
    th={"trakt-api-key":tk,"trakt-api-version":"2","Content-Type":"application/json","User-Agent":"HomeDocker-Identity-Research/0.4"}
    show,_=fetch("https://api.trakt.tv/shows/"+SID,th)
    ids=show.get("ids",{})
    tid=idnum(ids.get("trakt"))
    if ids.get("imdb")!=SID or not tid:
        raise SystemExit("Trakt parent not verified")
    season_results=[]
    for s in SEASONS:
        eps,_=fetch(f"https://api.trakt.tv/shows/{tid}/seasons/{s}?extended=full",th)
        if not isinstance(eps,list) or len(eps)>2000:
            raise SystemExit("Invalid or oversized season")
        season_results.extend(ep for ep in eps if isinstance(ep,dict))
    external=group(season_results,pair)
    external_ids=Counter((v.get("ids") or {}).get("imdb") for v in season_results)
    totals=Counter()
    prior=None
    strong_offsets=[]
    for s in SEASONS:
        c=Counter()
        offsets=Counter()
        dates=Counter()
        sh_slots=[p for p in ordered if p[0]==s]
        tr_slots={p for p in external if p and p[0]==s}
        print("SEASON",s,"SH slots",len(sh_slots),"Trakt slots",len(tr_slots),"same slot set",set(sh_slots)==tr_slots)
        for p in sh_slots:
            v=sh[p][0]
            ee=external.get(p,[])
            if not released(v):
                c["unreleased"]+=1
                continue
            if len(ee)!=1:
                c["trakt_missing_or_duplicate_slot"]+=1
                continue
            ep=ee[0]
            eid=(ep.get("ids") or {}).get("imdb")
            rr=by_id.get(eid,[])
            if not eid or len(rr)!=1 or external_ids[eid]!=1:
                c["missing_or_ambiguous_episode_id"]+=1
                continue
            row=rr[0]
            absolute=pair(row)[1]
            offset=absolute-ordinal[p]
            offsets[offset]+=1
            d=day(v.get("released") or v.get("airDate"))
            td=day(ep.get("first_aired"))
            same_day=bool(d and td and d==td)
            sh_name=title(v.get("title") or v.get("name"))
            tr_name=title(ep.get("title"))
            same_title=bool(sh_name and sh_name==tr_name)
            nested=v.get("ids") if isinstance(v.get("ids"),dict) else {}
            explicit={x for x in (nested.get("imdb"),v.get("_imdbId"),v.get("imdb_id"),v.get("id")) if isinstance(x,str) and re.fullmatch(r"tt[0-9]+",x)}
            conflict=bool(explicit and explicit!={eid})
            year_ok=bool(d and row.get("year")==d.year)
            if same_day: c["date_agrees"]+=1
            if same_title: c["title_agrees"]+=1
            if conflict: c["explicit_conflict"]+=1
            if not year_ok: c["year_conflict"]+=1
            if same_day and same_title and year_ok and not conflict:
                c["title_date_id_candidate"]+=1
                strong_offsets.append((p,ordinal[p],absolute,offset))
            if (same_day and same_title and year_ok and not conflict and
                    (row.get("votes") or 0)>=20 and row.get("rating") and
                    not v.get("rating") in (None,"0",0,"")):
                c["already_has_rating_field"]+=1
            if prior is None or prior[3]!=offset or p==sh_slots[-1] or p==sh_slots[0]:
                print("OFFSET_SAMPLE",json.dumps({"sh_slot":p,"ordinal":ordinal[p],"imdb_absolute":absolute,
                    "offset":offset,"trakt_absolute_number":ep.get("number_abs"),"same_date":same_day,
                    "same_title":same_title,"year_agrees":year_ok,"explicit_conflict":conflict},sort_keys=True))
            prior=(p,ordinal[p],absolute,offset)
        print("SUMMARY",s,json.dumps({"offsets":dict(offsets),"counts":dict(c)},sort_keys=True))
        totals.update(c)
    print("TOTAL",json.dumps(dict(totals),sort_keys=True))
    previous=None
    for item in strong_offsets:
        if previous and previous[3]!=item[3]:
            print("TITLE_DATE_ANCHOR_TRANSITION",previous,item)
        previous=item
    print("READ ONLY: Trakt slot agreement is conditional evidence, not verified production mapping.")

if __name__=="__main__":
    try:
        run()
    except (KeyboardInterrupt, EOFError):
        raise SystemExit("Cancelled; no ratings applied")
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        raise SystemExit("INCOMPLETE: "+type(exc).__name__)
