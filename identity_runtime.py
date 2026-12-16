"""Opt-in local shadow runtime. No external requests, approvals or rating writes."""
import collections
import datetime as dt
import hashlib
import json
import threading
import time

import episode_ratings as er
import identity_shadow as sh
import identity_worker as iw
import identity_snapshot as sn

QUEUE_BYTES=1024*1024
ENTRY_BYTES=512*1024
RESERVE_BYTES=QUEUE_BYTES+iw.MAX_CACHE_BYTES
MAX_VIDEOS=4000
POLICY="beta2a-shadow-v1"

def projection(meta,sid):
    """Only identity facts, not descriptions, artwork, URLs or rating values."""
    if (not isinstance(meta,dict) or meta.get("id")!=sid
        or sh.explicit_ids(meta)!={sid} or not isinstance(meta.get("videos"),list)
        or len(meta["videos"])>MAX_VIDEOS):
        raise ValueError("invalid parent or size")
    videos=[]
    for v in meta["videos"]:
        if not isinstance(v,dict):
            raise ValueError("invalid video")
        a={}
        for field in ("id","season","episode","title","name","released","airDate",
                      "_imdbId","imdb_id","imdbId"):
            if field not in v:
                continue
            x=v[field]
            if x is None:
                continue
            if type(x) not in (str,int) or (isinstance(x,str) and len(x)>1024):
                raise ValueError("invalid identity field")
            a[field]=x
        nested=v.get("ids")
        if isinstance(nested,dict) and isinstance(nested.get("imdb"),str):
            if len(nested["imdb"])>64:
                raise ValueError("invalid nested ID")
            a["ids"]={"imdb":nested["imdb"]}
        a["available"]=v.get("available") is not False
        if er.valid_rating(v.get("rating")):
            a["rating"]=1
        videos.append(a)
    b=json.dumps({"id":sid,"videos":videos},ensure_ascii=False,
                 separators=(",",":"),allow_nan=False).encode("utf-8")
    if len(b)>ENTRY_BYTES:
        raise ValueError("projection bound")
    return b

class RuntimeShadow:
    """Single local worker; bounded immutable jobs and pending-only results.

    generation() returns a tuple (source revision, overrides token, DB token,
    UTC day). Source activation restarts the process. The input is the already
    built canonical detail; no loopback or upstream reads.
    """
    def __init__(self,generation,read_rows,min_votes,*,clock=time.monotonic):
        if type(min_votes) is not int or min_votes<20:
            raise ValueError("policy")
        self.generation=generation
        self.read_rows=read_rows
        self.min_votes=min_votes
        self.clock=clock
        self.cv=threading.Condition()
        self.pending=collections.deque()
        self.keys=set()
        self.cache=collections.OrderedDict()
        self.active=None
        self.input_bytes=0
        self.cache_bytes=0
        self.stats=collections.Counter()
        self.gen=None
        self.closed=False
        self.thread=None

    def start(self):
        with self.cv:
            if self.closed:
                raise RuntimeError("closed")
            if self.thread is None:
                self.thread=threading.Thread(target=self.run,name="identity-runtime-shadow",daemon=True)
                self.thread.start()

    def remove(self,key):
        item=self.cache.pop(key,None)
        if item:
            self.cache_bytes-=len(item[1])

    def sync(self,gen):
        if gen!=self.gen:
            self.gen=gen
            self.cache.clear()
            self.cache_bytes=0
            while self.pending:
                job=self.pending.popleft()
                self.keys.discard(job[0])
                self.input_bytes-=len(job[1])
                self.stats["stale_dropped"]+=1
        now=self.clock()
        for k,v in list(self.cache.items()):
            if v[0]<=now:
                self.remove(k)

    def submit(self,sid,meta,expected,ttl):
        # Only cold successful detail builds invoke this. Lock contention,
        # large projections and queue pressure skip instead of waiting.
        if not self.cv.acquire(blocking=False):
            return "busy"
        try:
            if self.closed or self.thread is None:
                return "disabled"
            gen=self.generation()
            self.sync(gen)
            if gen!=expected or gen[2] is None or ttl<=0:
                self.stats["stale_dropped"]+=1
                return "stale"
            if not isinstance(sid,str) or not iw.ID.fullmatch(sid):
                return "ineligible"
            if len(self.pending)>=iw.MAX_PENDING or self.input_bytes>=QUEUE_BYTES:
                self.stats["queue_full"]+=1
                return "full"
            try:
                body=projection(meta,sid)
                key=(gen,sid,hashlib.sha256(body).hexdigest(),POLICY,self.min_votes)
            except (ValueError,TypeError,OverflowError):
                self.stats["projection_rejected"]+=1
                return "ineligible"
            if key in self.cache:
                self.cache.move_to_end(key)
                if not self.cache[key][1]:
                    self.stats["cooldown_hits"]+=1
                    return "cooldown"
                self.stats["cache_hits"]+=1
                return "cached"
            if key in self.keys:
                self.stats["joined"]+=1
                return "inflight"
            if self.input_bytes+len(body)>QUEUE_BYTES:
                self.stats["queue_full"]+=1
                return "full"
            expires=self.clock()+min(iw.TTL,ttl)
            self.pending.append((key,body,expires))
            self.keys.add(key)
            self.input_bytes+=len(body)
            self.stats["submitted"]+=1
            self.cv.notify()
            return "queued"
        finally:
            self.cv.release()

    def run(self):
        while True:
            with self.cv:
                while not self.pending and not self.closed:
                    self.cv.wait()
                if self.closed:
                    return
                key,body,expires=self.pending.popleft()
                self.active=key
            gen,sid,_,_,_=key
            data=b""
            outcome="failed"
            n=0
            try:
                if self.generation()!=gen or self.clock()>=expires:
                    outcome="stale_dropped"
                else:
                    built,rows=self.read_rows(sid)
                    if not isinstance(built,str) or not built:
                        raise ValueError("missing snapshot timestamp")
                    proposals=iw.local_proposals(json.loads(body),sid,rows,
                        today=dt.date.fromisoformat(gen[3]),min_votes=self.min_votes)
                    data=iw.encode_pending(sid,proposals)
                    n=len(proposals)
                    outcome="completed"
            except Exception:
                data=b""
                outcome="failed"
            with self.cv:
                self.keys.discard(key)
                self.active=None
                self.input_bytes-=len(body)
                try:
                    current=self.generation()
                    self.sync(current)
                except Exception:
                    current=None
                if self.closed or current!=gen or self.clock()>=expires:
                    outcome="stale_dropped"
                self.stats[outcome]+=1
                if outcome=="completed" or outcome=="failed":
                    expiry=min(expires,self.clock()+(iw.TTL if outcome=="completed" else iw.FAIL_TTL))
                    self.remove(key)
                    self.cache[key]=(expiry,data if outcome=="completed" else b"",
                                     n if outcome=="completed" else 0)
                    self.cache_bytes+=len(self.cache[key][1])
                    while len(self.cache)>iw.MAX_ENTRIES or self.cache_bytes>iw.MAX_CACHE_BYTES:
                        self.remove(next(iter(self.cache)))
                        self.stats["evicted"]+=1
                # Do not retain references to the large matching inputs while idle.
                body=data=None
                rows=proposals=None

    def snapshot(self):
        with self.cv:
            try:
                current=self.generation()
            except Exception:
                current=None
            now=self.clock()
            valid=[v for k,v in self.cache.items() if k[0]==current and v[0]>now]
            return dict(self.stats,enabled=not self.closed and self.thread is not None,
                mode="shadow",trakt_enabled=False,ratings_applied=0,
                queued_now=len(self.pending),active=int(self.active is not None),
                queue_bytes=self.input_bytes,queue_max_bytes=QUEUE_BYTES,
                cache_bytes=self.cache_bytes,cache_max_bytes=iw.MAX_CACHE_BYTES,
                entries=len(self.cache),pending_candidates=sum(v[2] for v in valid))

    def close(self,timeout=2):
        with self.cv:
            self.closed=True
            self.input_bytes-=sum(len(job[1]) for job in self.pending)
            self.pending.clear()
            self.keys.clear()
            self.cache.clear()
            self.cache_bytes=0
            # Active input is still accounted until completion.
            if self.active is None:
                self.input_bytes=0
            self.cv.notify_all()
            t=self.thread
        if t is not None:
            t.join(timeout)
        return t is None or not t.is_alive()
