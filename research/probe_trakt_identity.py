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

SAMPLES = (("Overgeared","tt43691353"),("Doctor X","tt39328047"),
           ("Frieren","tt22248376"),("One Piece","tt0388629"))
BASE = "http://127.0.0.1:18123"
CONTAINER = "homedocker-metadata-bridge"
TODAY = dt.datetime.now(dt.timezone.utc).date()

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

opener = urllib.request.build_opener(NoRedirect)

def fetch(url, headers=None):
    start = time.monotonic()
    with opener.open(urllib.request.Request(url, headers=headers or {}), timeout=12) as resp:
        data = resp.read(8*1024*1024+1)
        if len(data)>8*1024*1024:
            raise ValueError("response exceeds 8 MiB")
        return json.loads(data), round((time.monotonic()-start)*1000,1)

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
print(json.dumps([dict(r) for r in db.execute('SELECT episode_id,season,episode,title,original_title,year,rating,votes FROM episodes WHERE parent_id=? AND season=1',(sys.argv[1],))]))
db.close()
"""
    raw=subprocess.check_output(["sudo","docker","exec",CONTAINER,"python3","-B","-c",code,sid],timeout=20)
    return json.loads(raw)

def run():
    status,_=fetch(BASE+"/ratings/status")
    if not status.get("enabled") or status.get("status")!="ready" or status.get("min_votes")!=20:
        raise SystemExit("Local rating index not ready with 20-vote policy")
    key=getpass.getpass("Own Trakt development Client ID (not secret/token): ").strip()
    if not key:
        raise SystemExit("No Client ID")
    headers={"trakt-api-key":key,"trakt-api-version":"2","Content-Type":"application/json","User-Agent":"HomeDocker-Identity-Research/0.1"}
    for label,sid in SAMPLES:
        try:
            meta,_=fetch(BASE+"/meta/series/"+sid+".json")
            videos=[v for v in meta["meta"].get("videos",[]) if isinstance(v,dict) and pair(v) and pair(v)[0]==1]
            rows=local_rows(sid)
            show,ms1=fetch("https://api.trakt.tv/shows/"+sid,headers)
            if show.get("ids",{}).get("imdb")!=sid:
                print(label,"Trakt parent not verified; skipped")
                continue
            tid=show["ids"]["trakt"]
            if type(tid) is not int or tid<=0:
                print(label,"invalid Trakt show ID; skipped")
                continue
            eps,ms2=fetch(f"https://api.trakt.tv/shows/{tid}/seasons/1?extended=full",headers)
            if not isinstance(eps,list):
                raise ValueError("unexpected season response")
            local,external={},{}
            for row in rows:
                local.setdefault(pair(row),[]).append(row)
            for ep in eps:
                if isinstance(ep,dict):
                    external.setdefault(pair(ep),[]).append(ep)
            c=Counter()
            pairs=Counter(pair(v) for v in videos)
            for v in videos:
                p=pair(v)
                if not released(v):
                    continue
                c["aired"]+=1
                rr=local.get(p,[])
                if pairs[p]!=1 or len(rr)!=1:
                    c["local_ambiguous_or_missing"]+=1
                    continue
                row=rr[0]
                if row.get("votes") is None or row["votes"]<20 or not row.get("rating"):
                    c["local_unqualified"]+=1
                    continue
                c["eligible_local"]+=1
                try:
                    rated=0<float(v.get("rating") or 0)<=10
                except (ValueError,TypeError):
                    rated=False
                if not rated:
                    c["currently_unrated"]+=1
                ee=external.get(p,[])
                if len(ee)!=1:
                    c["trakt_slot_missing_or_ambiguous"]+=1
                    continue
                ep=ee[0]
                eid=(ep.get("ids") or {}).get("imdb")
                if not eid:
                    c["trakt_imdb_missing"]+=1
                    continue
                if eid!=row["episode_id"]:
                    c["trakt_imdb_conflict"]+=1
                    continue
                c["trakt_imdb_agrees"]+=1
                name=title(v.get("title") or v.get("name"))
                if name and name==title(ep.get("title")):
                    c["trakt_title_agrees"]+=1
                    if not rated:
                        c["unrated_candidate_title_and_id"]+=1
            print(label,json.dumps(dict(c),sort_keys=True),"Trakt ms",ms1,ms2)
        except urllib.error.HTTPError as exc:
            print(label,"HTTP",exc.code)
            if exc.code in (401,403,429):
                print("Stopping; check application access or rate limit.")
                break
        except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:
            print(label,"probe failed",type(exc).__name__)
    print("Research only: counts are candidate evidence, not authorization to apply ratings.")

if __name__=="__main__":
    run()
