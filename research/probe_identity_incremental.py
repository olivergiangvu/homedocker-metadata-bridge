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
SEASONS = (14, 15, 16, 17, 18, 19)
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



def episode_imdb(v):
    ids=v.get("ids") if isinstance(v.get("ids"),dict) else {}
    x=ids.get("imdb")
    return x if isinstance(x,str) and re.fullmatch(r"tt[0-9]+",x) else None

def sh_explicit(v):
    ids=v.get("ids") if isinstance(v.get("ids"),dict) else {}
    return {x for x in (ids.get("imdb"),v.get("_imdbId"),v.get("imdb_id"),v.get("imdbId"),v.get("id"))
            if isinstance(x,str) and re.fullmatch(r"tt[0-9]+",x)}

def named(v):
    k=title(v.get("title") or v.get("name"))
    if not k or re.fullmatch(r"(?:episode|ep|part|chapter)?\s*\d+(?:\s+\d+)?",k):
        return None
    return k

def sh_day(v):
    return day(v.get("released") or v.get("airDate"))

def tr_day(v):
    return day(v.get("first_aired"))

def valid_rating(v):
    try:
        return not isinstance(v,bool) and 0<float(v)<=10
    except (ValueError,TypeError):
        return False

def span(values):
    vs=[v for v in values if type(v) is int and v>0]
    return [min(vs),max(vs)] if vs else None

def local_candidates(videos, all_videos, rows, sid):
    # Deliberately conservative: global title uniqueness, year, explicit ID
    # consistency and canonical video ID. No ordinal inference.
    names = {}
    by_id = group(rows, lambda r:r.get("episode_id"))
    by_slot = group(rows,pair)
    sh_names = Counter(named(v) for v in all_videos)
    for row in rows:
        for field in ("title","original_title"):
            k = named({"title":row.get(field)})
            if k:
                names.setdefault(k,set()).add(row.get("episode_id"))
    out = {}
    for v in videos:
        p = pair(v)
        k = named(v)
        d = sh_day(v)
        if not p or not k or sh_names[k]!=1 or not d or not released(v):
            continue
        eids = names.get(k,set())
        if len(eids)!=1:
            continue
        eid = next(iter(eids))
        rr = by_id.get(eid,[])
        if not isinstance(eid,str) or not re.fullmatch(r"tt[0-9]+",eid) or len(rr)!=1:
            continue
        row = rr[0]
        if len(by_slot.get(pair(row),[]))!=1 or row.get("year")!=d.year:
            continue
        if v.get("id")!=f"{sid}:{p[0]}:{p[1]}":
            continue
        explicit = sh_explicit(v)
        if explicit and explicit!={eid}:
            continue
        out[p]=(eid,pair(row),not valid_rating(v.get("rating")) and
                valid_rating(row.get("rating")) and (row.get("votes") or 0)>=20)
    counts=Counter(x[0] for x in out.values())
    return {p:x for p,x in out.items() if counts[x[0]]==1}

def run():
    health,_=fetch(BASE+"/health")
    status,_=fetch(BASE+"/ratings/status")
    if health.get("version")!="1.0.3" or status.get("status")!="ready" or status.get("min_votes")!=20:
        raise SystemExit("Expected v1.0.3 and ready 20-vote index")
    meta=fetch(BASE+"/meta/series/"+SID+".json")[0]["meta"]
    if meta.get("id")!=SID:
        raise SystemExit("Unexpected canonical parent")
    all_videos=[v for v in meta.get("videos",[]) if isinstance(v,dict)]
    videos=[v for v in all_videos if pair(v)]
    rows=local_rows(SID)
    if not rows or len(rows)>20000 or len(all_videos)>20000:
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
    aired=[v for v in videos if released(v)]
    sh_dates=group(aired,sh_day)
    sh_names=group(aired,lambda v:(sh_day(v),named(v)))
    loc=local_candidates(videos,all_videos,rows,SID)
    lc=Counter()
    for p,(eid,ip,qualified) in loc.items():
        lc["unique_title_year_candidates"]+=1
        if qualified:
            lc["unrated_local_candidates"]+=1
            lc["unrated_cross_slot" if p!=ip else "unrated_same_slot"]+=1
    print("LOCAL_ONLY",json.dumps(dict(lc),sort_keys=True))
    tk=getpass.getpass("Own Trakt Client ID (hidden): ").strip()
    if not tk:
        raise SystemExit("No credential")
    th={"trakt-api-key":tk,"trakt-api-version":"2","Content-Type":"application/json","User-Agent":"HomeDocker-Identity-Research/0.5"}
    show,_=fetch("https://api.trakt.tv/shows/"+SID,th)
    ids=show.get("ids",{})
    tid=idnum(ids.get("trakt"))
    if ids.get("imdb")!=SID or not tid:
        raise SystemExit("Trakt parent not verified")
    external=[]
    for s in SEASONS:
        eps,_=fetch(f"https://api.trakt.tv/shows/{tid}/seasons/{s}?extended=full",th)
        if not isinstance(eps,list) or len(eps)>2000 or any(not isinstance(ep,dict) for ep in eps):
            raise SystemExit("Invalid or oversized season")
        external.extend(eps)
        matched_rows=[by_id[episode_imdb(ep)][0] for ep in eps if episode_imdb(ep) and len(by_id.get(episode_imdb(ep),[]))==1]
        print("TRAKT_LAYOUT",s,json.dumps({"count":len(eps),"returned_seasons":distribution(eps),
             "number_range":span(ep.get("number") for ep in eps),
             "number_abs_range":span(ep.get("number_abs") for ep in eps),
             "imdb_absolute_range":span(row["episode"] for row in matched_rows),
             "imdb_id_found":len(matched_rows),
             "number_abs_equals_imdb_slot":sum(1 for ep in eps if episode_imdb(ep) and len(by_id.get(episode_imdb(ep),[]))==1 and ep.get("number_abs")==by_id[episode_imdb(ep)][0]["episode"])},sort_keys=True))
    external_ids=Counter(episode_imdb(v) for v in external)
    external_slots=Counter(pair(v) for v in external)
    tr_names=Counter((tr_day(v),named(v)) for v in external)
    tr_dates=Counter(tr_day(v) for v in external)
    records=[]
    totals=Counter()
    sh_seasons=Counter()
    for ep in external:
        totals["trakt_rows"]+=1
        eid=episode_imdb(ep)
        p=pair(ep)
        rr=by_id.get(eid,[])
        if not p or external_slots[p]!=1 or not eid or external_ids[eid]!=1 or len(rr)!=1:
            totals["invalid_or_ambiguous_external_identity"]+=1
            continue
        row=rr[0]
        d=tr_day(ep)
        if not d or d>TODAY:
            totals["invalid_or_future_trakt_date"]+=1
            continue
        k=named(ep)
        names=sh_names.get((d,k),[]) if k else []
        dates=sh_dates.get(d,[])
        if k and len(names)==1 and tr_names[(d,k)]==1:
            v=names[0]
            method="unique_title_and_date"
        elif len(dates)==1 and tr_dates[d]==1:
            v=dates[0]
            method="date_only_unverified"
        else:
            totals["no_unique_date_title_candidate"]+=1
            continue
        sp=pair(v)
        explicit=sh_explicit(v)
        if (explicit and explicit!={eid}) or row.get("year")!=d.year:
            totals["explicit_or_year_conflict"]+=1
            continue
        if v.get("id")!=f"{SID}:{sp[0]}:{sp[1]}":
            totals["canonical_video_id_conflict"]+=1
            continue
        if explicit=={eid}:
            method="shared_explicit_id_and_date"
        records.append((sp,p,row["episode"],ordinal[sp],method,eid,
                        valid_rating(v.get("rating")),valid_rating(row.get("rating")) and (row.get("votes") or 0)>=20))
    counts=Counter(r[0] for r in records)
    anchors=[]
    overlap=Counter()
    prior_window=Counter()
    for sp,p,absolute,n,method,eid,has_rating,qualified in sorted(records):
        if counts[sp]!=1:
            totals["duplicate_sh_assignment"]+=1
            continue
        totals[method]+=1
        sh_seasons[sp[0]]+=1
        if method!="date_only_unverified":
            anchors.append((sp,p,absolute,n,absolute-n))
            if qualified and not has_rating:
                totals["unrated_title_or_explicit_candidate"]+=1
                classification="external_incremental"
                if sp in loc:
                    classification=("local_external_agree" if loc[sp][0]==eid else "local_external_conflict")
                overlap[classification]+=1
                if p[0] in (16,17,18,19):
                    prior_window[classification]+=1
    print("TOTAL",json.dumps(dict(totals),sort_keys=True))
    print("LOCAL_EXTERNAL_OVERLAP",json.dumps(dict(overlap),sort_keys=True))
    print("PRIOR_S16_S19_OVERLAP",json.dumps(dict(prior_window),sort_keys=True))
    print("SH_SEASONS_REACHED",json.dumps(dict(sh_seasons),sort_keys=True))
    print("STRONG_ANCHOR_OFFSETS",json.dumps(dict(Counter(a[4] for a in anchors)),sort_keys=True))
    if anchors:
        print("FIRST_LAST_STRONG_ANCHOR",anchors[0],anchors[-1])
    for left,right in zip(anchors,anchors[1:]):
        if left[4]!=right[4]:
            print("STRONG_OFFSET_TRANSITION",left,right)
            if right[3]==left[3]+1 and 1<right[2]-left[2]<=10:
                for n in range(left[2]+1,right[2]):
                    rr=local.get((1,n),[])
                    if len(rr)==1:
                        row=rr[0]
                        print("IMDB_INTERVENING_RECORD",json.dumps({"absolute":n,"episode_id":row["episode_id"],
                            "title":row["title"],"year":row["year"]},ensure_ascii=False))
    print("READ ONLY: date-only matches are not accepted; all results remain research candidates.")

if __name__=="__main__":
    try:
        run()
    except (KeyboardInterrupt, EOFError):
        raise SystemExit("Cancelled; no ratings applied")
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        raise SystemExit("INCOMPLETE: "+type(exc).__name__)
