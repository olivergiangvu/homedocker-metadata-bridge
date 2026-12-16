"""Beta 1B: local shadow snapshot consistency, not a runtime hook.

Revision preparation performs metadata I/O and hashing; it must NOT run on
a production request thread. Observations are optimistic, not a transaction
across upstream metadata and SQLite. Returned evidence is never approved.
"""
import datetime as dt
import hashlib
import json
import os
import re
import time
from contextlib import closing

import episode_ratings as er
import identity_shadow as sh
import identity_worker as iw

POLICY="beta1b-local-shadow-v1"
MAX_IDENTITY_BYTES=8*1024*1024

class StaleSnapshot(ValueError):
    pass

def digest(value):
    data=json.dumps(value,sort_keys=True,ensure_ascii=True,separators=(",",":"),
                    allow_nan=False).encode("ascii")
    if len(data)>MAX_IDENTITY_BYTES:
        raise ValueError("identity payload bound")
    return hashlib.sha256(data).hexdigest()

def identity_fingerprint(meta,sid):
    if (not isinstance(meta,dict) or meta.get("id")!=sid
        or sh.explicit_ids(meta)!={sid} or not isinstance(meta.get("videos"),list)
        or len(meta["videos"])>sh.MAX_ROWS):
        raise ValueError("invalid canonical parent or videos")
    facts=[]
    for v in meta["videos"]:
        if not isinstance(v,dict):
            facts.append(None)
            continue
        # Include every field read by Alpha 1b, including order and rating
        # eligibility. No artwork, descriptions, URLs or raw provider data.
        facts.append([v.get("id"),er.pair(v),v.get("title") or v.get("name"),
                      v.get("released") or v.get("airDate"),sorted(sh.explicit_ids(v)),
                      v.get("available") is False,er.valid_rating(v.get("rating"))])
    return digest([sid,facts])

def file_token(path):
    st=os.stat(path)
    return (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns)

def utc_today():
    return dt.datetime.now(dt.timezone.utc).date()

class LocalSnapshot:
    """Callbacks observe current source/DB state and load current metadata.

    state() returns (active source revision, built_at, file token, UTC date).
    read_rows(sid) returns (built_at read on same connection, rows).
    All callbacks run outside queue/cache locks; caller supplies bounded I/O.
    """
    def __init__(self,state,metadata,read_rows,*,min_votes=20):
        if type(min_votes) is not int or min_votes<20:
            raise ValueError("invalid rating policy")
        self.state=state
        self.metadata=metadata
        self.read_rows=read_rows
        self.min_votes=min_votes

    def capture(self,sid):
        if not isinstance(sid,str) or not iw.ID.fullmatch(sid):
            raise ValueError("invalid sid")
        before=self.state()
        if (not isinstance(before,tuple) or len(before)!=4
            or not isinstance(before[0],str) or not iw.REV.fullmatch(before[0])
            or not isinstance(before[1],str) or not before[1]
            or not isinstance(before[2],tuple) or len(before[2])!=4
            or type(before[3]) is not dt.date):
            raise ValueError("invalid observed state")
        meta=self.metadata(sid)
        identity=identity_fingerprint(meta,sid)
        if self.state()!=before:
            raise StaleSnapshot("state changed during capture")
        revision=digest([POLICY,self.min_votes,sid,before[0],before[1],
                         before[2],before[3].isoformat(),identity])
        return revision,meta,before

    def revision(self,sid):
        return self.capture(sid)[0]

    def load(self,sid,revision):
        current,meta,state=self.capture(sid)
        if current!=revision:
            raise StaleSnapshot("queued revision no longer current")
        built,rows=self.read_rows(sid)
        if built!=state[1] or self.state()!=state:
            raise StaleSnapshot("database or source changed during read")
        if (not isinstance(rows,list) or len(rows)>sh.MAX_ROWS
            or any(not isinstance(r,dict) for r in rows)):
            raise ValueError("invalid local rows")
        proposals=iw.local_proposals(meta,sid,rows,today=state[3],
                                     min_votes=self.min_votes)
        # Re-observe metadata too, not merely database generation.
        if self.revision(sid)!=revision:
            raise StaleSnapshot("identity changed during matching")
        return proposals

def read_local_rows(path,sid):
    """Index rows and build timestamp must come from the SAME connection."""
    with closing(er.connect(path)) as db:
        built=db.execute("SELECT value FROM index_info WHERE key='built_at'").fetchone()
        if built is None:
            raise ValueError("missing build timestamp")
        rows=[dict(r) for r in db.execute(
            "SELECT parent_id,episode_id,season,episode,title,original_title,year,rating,votes "
            "FROM episodes WHERE parent_id=? LIMIT ?",(sid,sh.MAX_ROWS+1))]
    if len(rows)>sh.MAX_ROWS:
        raise ValueError("oversized parent")
    return built[0],rows

def live_audit():
    """Explicit diagnostic inside existing v1.0.3 container, no writes."""
    import statistics
    import resource
    import urllib.request
    import bridge
    base="http://127.0.0.1:18123"
    admin="http://127.0.0.1:18124"
    def get(url,cap=8*1024*1024):
        with urllib.request.urlopen(url,timeout=15) as response:
            data=response.read(cap+1)
        if len(data)>cap:
            raise ValueError("oversized response")
        return json.loads(data)
    path=bridge.EPISODE_RATINGS_PATH
    if get(base+"/health").get("version")!="1.0.3":
        raise SystemExit("Expected v1.0.3")
    def state():
        a=file_token(path)
        source=get(admin+"/ui/api/sources",256*1024)
        status=get(base+"/ratings/status",64*1024)
        b=file_token(path)
        rev=source.get("active_revision")
        if (a!=b or source.get("pending_restart") or source.get("applying")
            or source.get("activation_error") or source.get("revision")!=rev
            or not isinstance(rev,str) or not iw.REV.fullmatch(rev)
            or status.get("status")!="ready" or not status.get("enabled")
            or status.get("min_votes")!=20):
            raise StaleSnapshot("source or database not settled")
        return rev,status["built_at"],b,utc_today()
    def metadata(sid):
        m=get(base+"/meta/series/"+sid+".json")["meta"]
        if bridge.ids_of(m).get("imdb")!=sid:
            raise ValueError("parent mismatch")
        return m
    snapshot=LocalSnapshot(state,metadata,lambda sid:read_local_rows(path,sid))
    initial=state()
    samples=(("One Piece","tt0388629"),("Naruto Shippuden","tt0988824"),
             ("Demon Slayer","tt9335498"),("Frieren","tt22248376"),
             ("Bleach","tt0434665"),("Breaking Bad","tt0903747"))
    durations={}
    calls={}
    def load(sid,rev):
        calls[sid]=calls.get(sid,0)+1
        t=time.monotonic()
        try:
            return snapshot.load(sid,rev)
        finally:
            durations[sid]=(time.monotonic()-t)*1000
    worker=iw.ShadowWorker(load)
    worker.start()
    total=0
    try:
        for label,sid in samples:
            t=time.monotonic()
            rev=snapshot.revision(sid)
            prepare=(time.monotonic()-t)*1000
            timings=[]
            def request():
                t=time.perf_counter_ns()
                result=worker.request(sid,rev)
                timings.append((time.perf_counter_ns()-t)/1e6)
                return result
            start=time.monotonic()
            statuses={}
            for _ in range(50):
                s,_= request()
                statuses[s]=statuses.get(s,0)+1
            while time.monotonic()-start<60:
                s,data=request()
                if s=="pending_evidence":
                    break
                if s=="cooldown":
                    raise SystemExit("INCONCLUSIVE: loader rejected "+label)
                time.sleep(.01)
            else:
                raise SystemExit("INCONCLUSIVE: loader deadline "+label)
            if snapshot.revision(sid)!=rev or state()!=initial:
                raise SystemExit("INCONCLUSIVE: revision changed "+label)
            records=json.loads(data)
            if any(r.get("decision")!="pending" or "rating" in r for r in records):
                raise SystemExit("FAIL: evidence projection")
            if calls.get(sid)!=1:
                raise SystemExit("FAIL: duplicate load "+label)
            hits=[]
            for _ in range(50):
                t=time.perf_counter_ns()
                s,b=worker.request(sid,rev)
                hits.append((time.perf_counter_ns()-t)/1e6)
                if s!="pending_evidence" or b!=data:
                    raise SystemExit("INCONCLUSIVE: cache hit changed")
            total+=len(records)
            print(label,json.dumps({"pending":len(records),"loads":calls[sid],
                 "prepare_ms":round(prepare,3),"loader_ms":round(durations[sid],3),
                 "request_median_ms":round(statistics.median(timings),4),
                 "request_max_ms":round(max(timings),4),
                 "hit_median_ms":round(statistics.median(hits),4),
                 "hit_max_ms":round(max(hits),4),"burst_status":statuses},sort_keys=True),flush=True)
        before=worker.snapshot()
        worker.invalidate()
        after=worker.snapshot()
        if after["entries"] or after["cache_bytes"] or after["queued_now"]:
            raise SystemExit("FAIL: invalidation")
        if state()!=initial:
            raise SystemExit("INCONCLUSIVE: snapshot changed")
        print("SUMMARY",json.dumps({"series":len(samples),"pending":total,
             "before_invalidation":before,"after_invalidation":after,
             "peak_process_rss_kib":resource.getrusage(resource.RUSAGE_SELF).ru_maxrss},sort_keys=True))
    finally:
        if not worker.close(5):
            raise SystemExit("INCONCLUSIVE: loader did not stop")
    print("BETA1B SHADOW PASS — no new rating applied; no runtime import")

if __name__=="__main__":
    live_audit()
