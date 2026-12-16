"""Beta 3B.2: read-only source-origin audit inside the existing container.

Only identity facts are compared. Never log URLs, raw metadata, provider
credentials, individual identity records or inferred approval packets.
"""
import datetime as dt
import json
import os
import resource
import time
import urllib.request
from collections import Counter
from contextlib import closing
from pathlib import Path

import episode_ratings as er
import identity_shadow as sh
import identity_auto as auto

BASE="http://127.0.0.1:18123"
UI="http://127.0.0.1:18124"
SAMPLES=(
    ("One Piece","tt0388629"),("Frieren","tt22248376"),
    ("Overgeared","tt43691353"),("Doctor X","tt39328047"),
    ("Attack on Titan","tt2560140"),("Demon Slayer","tt9335498"),
    ("Jujutsu Kaisen","tt12343534"),("Solo Leveling","tt21209876"),
    ("Breaking Bad","tt0903747"),("The Sopranos","tt0141842"),
    ("The Terminal List","tt11712058"),("Naruto Shippuden","tt0988824"),
    ("Bleach","tt0434665"),
)

def get(path,base=BASE,cap=8*1024*1024):
    with urllib.request.urlopen(base+path,timeout=25) as response:
        raw=response.read(cap+1)
    if len(raw)>cap:
        raise ValueError("local response bound")
    return json.loads(raw)

def facts(v):
    # Compare exact source fields, including malformed values, rather than
    # inferring an explicit ID from an aggregate or normalizing disagreements.
    keys=("id","season","episode","title","name","released","airDate","available",
          "_imdbId","imdb_id","imdbId")
    nested=v.get("ids")
    return [v.get(k) for k in keys]+[
        nested.get("imdb") if isinstance(nested,dict) else nested,
        auto.explicit_fields_valid(v)]

def origin_matches(raw,meta,sid):
    if (not isinstance(raw,dict) or not isinstance(meta,dict)
        or raw.get("id")!=sid or meta.get("id")!=sid
        or sh.explicit_ids(raw)!={sid} or sh.explicit_ids(meta)!={sid}
        or not auto.explicit_fields_valid(raw) or not auto.explicit_fields_valid(meta)):
        return False
    rv,mv=raw.get("videos"),meta.get("videos")
    if (not isinstance(rv,list) or not isinstance(mv,list)
        or len(rv)!=len(mv) or len(rv)>auto.MAX_ROWS
        or any(not isinstance(v,dict) for v in rv+mv)):
        return False
    return all(facts(a)==facts(b) for a,b in zip(rv,mv))

def analyze(raw,meta,sid,rows,*,today):
    if not origin_matches(raw,meta,sid):
        return Counter(origin_mismatch=1)
    p,s=auto.classify(meta,sid,rows,today=today,min_votes=20)
    if s["invalid_snapshot"]:
        return Counter(invalid_snapshot=1)
    c=Counter(s)
    c["origin_matched"]=1
    for a,b in zip(raw["videos"],meta["videos"]):
        if er.valid_rating(b.get("rating")):
            c["existing_rated"]+=1
        if er.pair(b) and auto.strict_release(b,today) and not er.valid_rating(b.get("rating")):
            c["eligible_unrated"]+=1
            ids=sh.explicit_ids(a)
            if len(ids)==1 and auto.explicit_fields_valid(a):
                c["unrated_with_source_explicit_id"]+=1
    by_vid={}
    for v in raw['videos']:
        if isinstance(v.get('id'),str):
            by_vid.setdefault(v['id'],[]).append(v)
    for x in p:
        if x["classification"]=="explicit_id_qualified":
            # Provenance check is separate from structural classifier.
            v=by_vid.get(x["video_id"],[])
            if len(v)!=1 or sh.explicit_ids(v[0])!={x["episode_id"]}:
                raise AssertionError("source explicit ID mismatch")
    assert c["explicit_id_qualified"]<=c["unrated_with_source_explicit_id"]
    return c

def audit():
    import bridge
    import source_config
    def file_token(p):
        try:
            st=os.stat(p)
            return (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns)
        except FileNotFoundError:
            return None
    path=bridge.EPISODE_RATINGS_PATH
    def state():
        a=file_token(path)
        src=get("/ui/api/sources",UI,256*1024)
        status=get("/ratings/status",cap=65536)
        b=file_token(path)
        rev=src.get("active_revision")
        if (not a or a!=b or src.get("pending_restart") or src.get("applying")
            or src.get("activation_error") or rev!=src.get("revision")
            or not isinstance(rev,str) or not auto.ia.HEX.fullmatch(rev)
            or status.get("status")!="ready" or not status.get("enabled")
            or status.get("min_votes")!=20):
            raise RuntimeError("unsettled snapshot")
        return (rev,status["built_at"],b,file_token(bridge.OVERRIDES_FILE),
                dt.datetime.now(dt.timezone.utc).date())
    if get("/health")["version"]!="1.0.3":
        raise RuntimeError("expected v1.0.3")
    initial=state()
    # Read active config without initialize_admin/activate_pending or writes.
    store=source_config.Store(Path(path).parent,bridge.SH,bridge.SH2)
    if source_config.fingerprint(store.active)!=initial[0]:
        raise RuntimeError("diagnostic source revision mismatch")
    bridge.BASES=store.bases()
    bridge.SOURCE_STORE=store
    total=Counter()
    for label,sid in SAMPLES:
        t=time.monotonic()
        raw=bridge.get_metadata("sh","series",sid)
        meta=get("/meta/series/"+sid+".json")["meta"]
        with closing(er.connect(path)) as db:
            built=db.execute("SELECT value FROM index_info WHERE key='built_at'").fetchone()
            rows=[dict(r) for r in db.execute(
                "SELECT parent_id,episode_id,season,episode,title,original_title,year,rating,votes "
                "FROM episodes WHERE parent_id=? LIMIT ?",(sid,auto.MAX_ROWS+1))]
        if not built or built[0]!=initial[1] or state()!=initial:
            raise RuntimeError("snapshot changed")
        started=time.monotonic()
        c=analyze(raw,meta,sid,rows,today=initial[4])
        elapsed=(time.monotonic()-started)*1000
        # Reject a changing aggregate snapshot; no identity records printed.
        if get("/meta/series/"+sid+".json")["meta"]!=meta or state()!=initial:
            raise RuntimeError("aggregate or snapshot changed")
        total.update(c)
        print(label,json.dumps(dict(c,classification_ms=round(elapsed,3),
            total_ms=round((time.monotonic()-t)*1000,3)),sort_keys=True),flush=True)
    print("SUMMARY",json.dumps(dict(total,series_sampled=len(SAMPLES),
        peak_process_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        production_approvals_created=0,ratings_applied=0),sort_keys=True))
    if total["origin_matched"]!=len(SAMPLES) or total["invalid_snapshot"]:
        raise SystemExit("INCONCLUSIVE: source identity parity incomplete")
    print("BETA3B ORIGIN AUDIT PASS — evidence classification only")

if __name__=="__main__":
    try:
        audit()
    except Exception as exc:
        # Exceptions may contain private upstream request URLs.
        raise SystemExit("INCONCLUSIVE: "+type(exc).__name__) from None
