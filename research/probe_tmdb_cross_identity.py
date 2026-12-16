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

SAMPLES = (("Frieren","tt22248376",{1,14,28}),("One Piece","tt0388629",{1,2,3,4,5,7,8}))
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
    if health.get("version")!="1.0.3" or status.get("min_votes")!=20 or status.get("status")!="ready":
        raise SystemExit("Expected v1.0.3 with ready 20-vote index")
    tk=getpass.getpass("Own Trakt Client ID (hidden; paste and Enter): ").strip()
    mk=getpass.getpass("Own TMDB API Key v3 OR Read Access Token (hidden): ").strip()
    if mk.lower().startswith("bearer "):
        mk = mk[7:].strip()
    if not tk or not mk:
        raise SystemExit("Both read-only application credentials required")
    th={"trakt-api-key":tk,"trakt-api-version":"2","Content-Type":"application/json","User-Agent":"HomeDocker-Identity-Research/0.3"}
    v3=bool(re.fullmatch(r"[0-9a-fA-F]{32}",mk))
    print("TMDB authentication mode:", "API Key v3" if v3 else "Bearer token")
    def tmdb_fetch(url):
        from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
        u=urlsplit(url)
        if u.scheme!="https" or u.netloc!="api.themoviedb.org" or not u.path.startswith("/3/"):
            raise ValueError("Unexpected TMDB endpoint")
        headers={"Accept":"application/json"}
        if v3:
            q=parse_qsl(u.query,keep_blank_values=True)
            if any(k=="api_key" for k,_ in q):
                raise ValueError("Duplicate TMDB credential")
            url=urlunsplit(u._replace(query=urlencode(q+[("api_key",mk)])))
        else:
            headers["Authorization"]="Bearer "+mk
        return fetch(url,headers)
    for label,sid,selected in SAMPLES:
        try:
            payload,_=fetch(BASE+"/meta/series/"+sid+".json")
            meta=payload["meta"]
            if meta.get("id")!=sid:
                print(label,"unexpected metadata parent; skip")
                continue
            videos=meta.get("videos",[])
            rows=local_rows(sid)
            if len(rows)>20000:
                print(label,"oversized local sample; skip")
                continue
            local=group(rows,pair)
            sh=group(videos,pair)
            print("\n",label,"SH season layout",json.dumps(distribution(videos),sort_keys=True))
            print(label,"IMDb season layout",json.dumps(distribution(rows),sort_keys=True))
            c=Counter()
            for v in videos:
                if not isinstance(v,dict):
                    continue
                p=pair(v)
                if not p or len(sh[p])!=1:
                    c["invalid_or_duplicate"]+=1
                elif not released(v):
                    c["unreleased_or_missing_date"]+=1
                elif len(local.get(p,[]))!=1:
                    c["missing_or_ambiguous_imdb_slot"]+=1
                else:
                    c["unique_imdb_slot"]+=1
            print("LAYOUT",json.dumps(dict(c),sort_keys=True))
            show,_=fetch("https://api.trakt.tv/shows/"+sid,th)
            ids=show.get("ids",{})
            tid=idnum(ids.get("trakt"))
            if ids.get("imdb")!=sid or not tid:
                print("Trakt parent unverified; skip")
                continue
            eps,_=fetch(f"https://api.trakt.tv/shows/{tid}/seasons/1?extended=full",th)
            external=group(eps,pair)
            parent,_=tmdb_fetch("https://api.themoviedb.org/3/find/"+sid+"?external_source=imdb_id&language=en-US")
            shows=parent.get("tv_results",[])
            if len(shows)!=1:
                print("TMDB parent missing or ambiguous; skip")
                continue
            mid=idnum(shows[0].get("id"))
            if not mid or idnum(ids.get("tmdb"))!=mid:
                print("TMDB parent conflict or missing Trakt mapping; skip")
                continue
            result=Counter()
            for e in sorted(selected):
                p=(1,e)
                vv=sh.get(p,[])
                rr=local.get(p,[])
                ee=external.get(p,[])
                if len(vv)!=1 or len(rr)!=1 or len(ee)!=1:
                    result["ambiguous_slot"]+=1
                    continue
                v,row,ep=vv[0],rr[0],ee[0]
                eid=row.get("episode_id")
                tr_ids=ep.get("ids") or {}
                if not isinstance(eid,str) or not re.fullmatch(r"tt[0-9]+",eid) or tr_ids.get("imdb")!=eid:
                    result["trakt_id_conflict"]+=1
                    continue
                if not released(v) or (row.get("votes") or 0)<20 or not row.get("rating"):
                    result["local_unqualified"]+=1
                    continue
                found,ms=tmdb_fetch("https://api.themoviedb.org/3/find/"+eid+"?external_source=imdb_id&language=en-US")
                matches=found.get("tv_episode_results",[])
                if len(matches)!=1:
                    result["tmdb_missing_or_ambiguous"]+=1
                    print("S01E%02d"%e,"TMDB missing/ambiguous")
                    continue
                t=matches[0]
                tm_ep=idnum(t.get("id"))
                parent_ok=idnum(t.get("show_id"))==mid
                cross_ok=bool(tm_ep and tm_ep==idnum(tr_ids.get("tmdb")) and parent_ok)
                slot_ok=(t.get("season_number"),t.get("episode_number"))==p
                sh_name=v.get("title") or v.get("name")
                sh_key=title(sh_name)
                tr_name=ep.get("title")
                tm_name=t.get("name")
                sh_ids=v.get("ids") if isinstance(v.get("ids"),dict) else {}
                sh_tmdb={x for x in (idnum(sh_ids.get("tmdb")),idnum(v.get("_tmdbId")),idnum(v.get("tmdb_id"))) if x}
                sh_imdb={x for x in (sh_ids.get("imdb"),v.get("_imdbId"),v.get("imdb_id"),v.get("id")) if isinstance(x,str) and re.fullmatch(r"tt[0-9]+",x)}
                explicit_conflict=bool((sh_tmdb and sh_tmdb!={tm_ep}) or (sh_imdb and sh_imdb!={eid}))
                exact=bool(sh_key and sh_key in {title(tr_name),title(tm_name)})
                result["checked"]+=1
                if cross_ok:
                    result["trakt_tmdb_id_agrees"]+=1
                if slot_ok:
                    result["tmdb_slot_agrees"]+=1
                if cross_ok and slot_ok and not explicit_conflict and exact:
                    result["candidate_title_and_ids"]+=1
                elif cross_ok and slot_ok and not explicit_conflict and sh_tmdb=={tm_ep}:
                    result["candidate_shared_sh_tmdb_id"]+=1
                else:
                    result["needs_review"]+=1
                d=v.get("released") or v.get("airDate")
                print(json.dumps({"slot":p,"parent_ok":parent_ok,"cross_id_ok":cross_ok,
                    "tmdb_slot":[t.get("season_number"),t.get("episode_number")],
                    "sh_title":sh_name,"trakt_title":tr_name,"tmdb_title":tm_name,
                    "sh_tmdb_id_present":bool(sh_tmdb),"explicit_conflict":explicit_conflict,
                    "title_agrees":exact,"trakt_minus_sh_days":delta(d,ep.get("first_aired")),
                    "tmdb_minus_sh_days":delta(d,t.get("air_date")),"tmdb_ms":ms},ensure_ascii=False))
            print("SUMMARY",label,json.dumps(dict(result),sort_keys=True))
        except urllib.error.HTTPError as exc:
            print(label,"HTTP",exc.code)
            if exc.code in (401,403,429):
                raise SystemExit("INCOMPLETE: authentication, access or rate-limit failure. No ratings applied.")
        except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError) as exc:
            print(label,"probe failed",type(exc).__name__)
    print("RESEARCH ONLY. No ratings applied; provider agreement does not guarantee independent provenance.")

if __name__=="__main__":
    try:
        run()
    except (KeyboardInterrupt, EOFError):
        raise SystemExit("\nCancelled. No ratings applied.")
