"""Beta 1A: isolated local shadow worker. No production import or network I/O.

Only small pending identity proposals are cached, never ratings, approvals,
metadata payloads or provider responses. Caller owns revision construction,
input loading and policy. Explicit start/close; no automatic background task.
"""
import collections
import json
import re
import threading
import time

import identity_shadow as sh

MAX_PENDING = 8
MAX_ENTRIES = 32
MAX_CACHE_BYTES = 512 * 1024
MAX_ENTRY_BYTES = 128 * 1024
MAX_PROPOSALS = 2000
TTL = 300
FAIL_TTL = 60
ID = re.compile(r"tt[0-9]{1,16}")
REV = re.compile(r"[a-f0-9]{64}")
METHODS = {"explicit_id", "title_year_review"}

def valid_key(sid, revision):
    return (isinstance(sid,str) and ID.fullmatch(sid) is not None
            and isinstance(revision,str) and REV.fullmatch(revision) is not None)

def slot(x):
    if (not isinstance(x,(tuple,list)) or len(x)!=2
        or any(type(n) is not int or not 0<n<10**8 for n in x)):
        raise ValueError("invalid slot")
    return list(x)

def encode_pending(sid, proposals):
    """Strict projection of local shadow proposals; no approval or scores."""
    if not isinstance(proposals,list) or len(proposals)>MAX_PROPOSALS:
        raise ValueError("proposal bound")
    clean=[]
    vids,eids=set(),set()
    for p in proposals:
        if not isinstance(p,dict):
            raise ValueError("invalid proposal")
        a,b=slot(p.get("sh_slot")),slot(p.get("imdb_slot"))
        vid,eid=p.get("video_id"),p.get("episode_id")
        method=p.get("evidence")
        if (vid!=f"{sid}:{a[0]}:{a[1]}" or not isinstance(eid,str)
            or not ID.fullmatch(eid) or eid==sid or vid in vids or eid in eids
            or not isinstance(method,str) or method not in METHODS):
            raise ValueError("invalid or conflicting proposal")
        vids.add(vid)
        eids.add(eid)
        clean.append(dict(video_id=vid,episode_id=eid,sh_slot=a,imdb_slot=b,
                          evidence=method,decision="pending"))
    data=json.dumps(clean,separators=(",",":"),ensure_ascii=True).encode("ascii")
    if len(data)>MAX_ENTRY_BYTES:
        raise ValueError("entry byte bound")
    return data

def local_proposals(meta,sid,rows,*,today,min_votes=20):
    proposals,stats=sh.propose(meta,sid,rows,today=today,min_votes=min_votes)
    if any(stats[k] for k in ("parent_conflict","invalid_input","oversized_series",
                              "invalid_policy","row_parent_or_id_conflict")):
        raise ValueError("invalid local snapshot")
    return proposals

class ShadowWorker:
    """One opt-in worker, bounded pending keys and immutable result bytes.

    loader(sid, revision) must load a consistent local snapshot and return
    local proposal list, or raise. It is called outside all queue/cache locks.
    No loader callback is run on request(). The revision must bind canonical
    metadata identity, active source config, IMDb snapshot, resolver policy,
    and UTC airing day; this prototype does not compute it in a request.
    """
    def __init__(self,loader,*,clock=time.monotonic):
        if not callable(loader):
            raise TypeError("loader required")
        self._loader=loader
        self._clock=clock
        self._cv=threading.Condition()
        self._pending=collections.deque()
        self._queued=set()
        self._active=None
        self._cache=collections.OrderedDict()
        self._bytes=0
        self._epoch=0
        self._closed=False
        self._thread=None
        self._stats=collections.Counter()

    def start(self):
        with self._cv:
            if self._closed:
                raise RuntimeError("worker closed")
            if self._thread is None:
                self._thread=threading.Thread(target=self._run,name="identity-shadow",daemon=True)
                self._thread.start()

    def _remove(self,key):
        item=self._cache.pop(key,None)
        if item is not None:
            self._bytes-=len(item[2])

    def _expire(self,now):
        for key,item in list(self._cache.items()):
            if item[0]<=now:
                self._remove(key)

    def _store(self,key,status,data,ttl):
        self._remove(key)
        self._cache[key]=(self._clock()+ttl,status,data)
        self._bytes+=len(data)
        while len(self._cache)>MAX_ENTRIES or self._bytes>MAX_CACHE_BYTES:
            self._remove(next(iter(self._cache)))
            self._stats["evicted"]+=1

    def request(self,sid,revision):
        """Return (status, immutable bytes or None); never wait for loader."""
        if not valid_key(sid,revision):
            return "invalid",None
        # If another thread owns bookkeeping, immediately fail open.
        if not self._cv.acquire(blocking=False):
            return "busy",None
        try:
            if self._closed or self._thread is None:
                return "disabled",None
            key=(self._epoch,sid,revision)
            self._expire(self._clock())
            item=self._cache.get(key)
            if item is not None:
                self._cache.move_to_end(key)
                self._stats["cache_"+item[1]]+=1
                return item[1],item[2] if item[1]=="pending_evidence" else None
            if key==self._active or key in self._queued:
                self._stats["joined"]+=1
                return "inflight",None
            if len(self._pending)>=MAX_PENDING:
                self._stats["queue_full"]+=1
                return "queue_full",None
            self._pending.append(key)
            self._queued.add(key)
            self._stats["queued"]+=1
            self._cv.notify()
            return "queued",None
        finally:
            self._cv.release()

    def invalidate(self):
        """Global generation change. In-flight old results cannot publish."""
        with self._cv:
            self._epoch+=1
            self._pending.clear()
            self._queued.clear()
            self._cache.clear()
            self._bytes=0
            self._stats["invalidated"]+=1

    def snapshot(self):
        with self._cv:
            self._expire(self._clock())
            return dict(self._stats,queued_now=len(self._pending),
                        active=int(self._active is not None),entries=len(self._cache),
                        cache_bytes=self._bytes,epoch=self._epoch,
                        enabled=not self._closed and self._thread is not None)

    def close(self,timeout=0):
        """Discard work/cache and join only for caller-supplied bounded time.

        Does not cancel a running loader. Never call from loader thread.
        """
        if not isinstance(timeout,(int,float)) or not 0<=timeout<=5:
            raise ValueError("invalid join timeout")
        with self._cv:
            self._closed=True
            self._epoch+=1
            self._pending.clear()
            self._queued.clear()
            self._cache.clear()
            self._bytes=0
            self._cv.notify_all()
            t=self._thread
        if t is not None:
            t.join(timeout)
        return t is None or not t.is_alive()

    def _run(self):
        while True:
            with self._cv:
                while not self._pending and not self._closed:
                    self._cv.wait()
                if self._closed:
                    return
                key=self._pending.popleft()
                self._queued.remove(key)
                self._active=key
            epoch,sid,revision=key
            try:
                data=encode_pending(sid,self._loader(sid,revision))
                status,ttl="pending_evidence",TTL
            except Exception:
                # Do not store exception text, provider payloads or credentials.
                data,status,ttl=b"","cooldown",FAIL_TTL
            with self._cv:
                self._active=None
                if self._closed or epoch!=self._epoch:
                    self._stats["discarded_stale"]+=1
                else:
                    self._store(key,status,data,ttl)
                    self._stats["completed" if status=="pending_evidence" else "failed"]+=1
