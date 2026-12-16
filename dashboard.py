"""Loopback observability and authenticated source configuration; polling is read-only."""
import functools
import json
import logging
import os
from pathlib import Path
import re
import shutil
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
import source_config

START = time.monotonic()
LOCK = threading.Lock()
PORT = 18124
ASSETS = Path(__file__).with_name("web")
BUCKETS = (5, 10, 15, 25, 50, 100, 250, 500, 1000, 3000, 10000)
PROVIDERS = {k: {"ok": 0, "errors": 0, "last_at": None, "last_ok": None, "last_ms": None, "catalogs": None, "searches": None} for k in ("sh", "tvdb")}
REQUESTS = {k: {"count": 0, "errors": 0, "sum_ms": 0.0, "last_ms": None, "buckets": [0]*(len(BUCKETS)+1)} for k in ("manifest", "series", "movie", "collection", "meta", "catalog", "search")}
SEARCH = {"hits":0,"misses":0,"expired":0,"evictions":0,"joined":0}
ENRICH = {k:0 for k in ("ratings_added","ratings_native","ratings_rejected","index_unavailable","series_changed","identity_mismatch","movie_logos","catalog_logos","collection_rebound","collection_unresolved","localization_served","localization_rejected")}
EVENTS = deque(maxlen=40)
MANIFEST = {"catalogs":None,"searches":None,"observed_at":None}


def register_sources(bases):
    with LOCK:
        for k in bases:
            if k not in PROVIDERS:
                PROVIDERS[k]={"ok":0,"errors":0,"last_at":None,"last_ok":None,"last_ms":None,"catalogs":None,"searches":None}


def count_search(key):
    with LOCK:
        SEARCH[key] += 1


def catalog_counts(obj):
    catalogs = obj.get("catalogs", [])
    if not isinstance(catalogs, list):
        return None, None
    return len(catalogs), sum(any(isinstance(x, dict) and x.get("name")=="search"
                                  for x in c["extra"]) for c in catalogs
                              if isinstance(c, dict) and isinstance(c.get("extra"), list))


def observe_manifest(obj):
    try:
        c,s = catalog_counts(obj)
        with LOCK:
            MANIFEST.update(catalogs=c,searches=s,observed_at=int(time.time()))
    except Exception:
        pass


def provider_result(provider, path, started, result):
    # No keys, title IDs, provider URLs or arbitrary log strings are retained.
    try:
        if provider not in PROVIDERS:
            return
        ok = isinstance(result, dict)
        stamp = int(time.time())
        elapsed = round((time.monotonic()-started)*1000, 2)
        counts = catalog_counts(result) if ok and path=="manifest.json" else None
        with LOCK:
            p=PROVIDERS[provider]
            p["ok" if ok else "errors"] += 1
            p.update(last_at=stamp,last_ok=ok,last_ms=elapsed)
            if counts is not None:
                p.update(catalogs=counts[0],searches=counts[1])
            if not ok:
                EVENTS.append({"at":stamp,"level":"warning","event":provider.upper()+" upstream request failed"})
    except Exception:
        pass


def track_raw(fn):
    @functools.wraps(fn)
    def wrapped(provider,path,query,key):
        started=time.monotonic()
        result=None
        try:
            result=fn(provider,path,query,key)
            return result
        finally:
            provider_result(provider,path,started,result[0] if result else None)
    return wrapped


def track_manifest(fn):
    @functools.wraps(fn)
    def wrapped(*args,**kwargs):
        result=fn(*args,**kwargs)
        observe_manifest(result)
        return result
    return wrapped


def request_kind(route):
    if route=="/manifest.json":
        return "manifest"
    if route.startswith("/meta/"):
        typ=route.split("/",3)[2]
        return typ if typ in ("series","movie","collection") else "meta"
    if route.startswith("/catalog/"):
        return "search" if "search=" in route else "catalog"
    return None


def track_request(fn):
    @functools.wraps(fn)
    def wrapped(self):
        kind=request_kind(urlsplit(self.path).path)
        if not kind:
            return fn(self)
        start=time.monotonic()
        self._dashboard_status=500
        try:
            return fn(self)
        finally:
            elapsed=(time.monotonic()-start)*1000
            status=self._dashboard_status
            with LOCK:
                r=REQUESTS[kind]
                r["count"]+=1
                r["errors"]+=int(status>=400)
                r["sum_ms"]+=elapsed
                r["last_ms"]=round(elapsed,2)
                r["buckets"][next((i for i,b in enumerate(BUCKETS) if elapsed<=b),len(BUCKETS))]+=1
    return wrapped


def observe_enrichment(**updates):
    try:
        with LOCK:
            for k,v in updates.items():
                if k in ENRICH and isinstance(v,int) and v>=0:
                    ENRICH[k]+=v
    except Exception:
        pass


def cache_snapshot(cache, has_counters=True):
    # Inspect resident state, never purge expired items or change LRU ordering.
    with cache.lock:
        d={"entries":len(cache.data),"bytes":cache.size,"max_bytes":cache.max_bytes,"max_items":cache.max_items,
           "expired_resident":sum(item[0]<=time.monotonic() for item in cache.data.values())}
        if has_counters:
            d.update({k:getattr(cache,k) for k in ("hits","misses","evictions","expired")})
        return d


def textfile(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def numberfile(path):
    v=textfile(path)
    try:
        return int(v)
    except (TypeError,ValueError):
        return None


def kvfile(path):
    raw=textfile(path)
    try:
        return {k:int(v) for k,v in (l.split() for l in raw.splitlines())}
    except (AttributeError,ValueError):
        return {}


def system(db):
    root=Path("/sys/fs/cgroup")
    mem=numberfile(root/"memory.current")
    stats=kvfile(root/"memory.stat")
    inactive=stats.get("inactive_file")
    io=[]
    for line in (textfile(root/"io.stat") or "").splitlines()[:16]:
        fields=line.split()
        if not fields or not re.fullmatch(r"\d+:\d+",fields[0]):
            continue
        try:
            pairs=dict(x.split("=",1) for x in fields[1:])
            io.append({"device":fields[0],"read_bytes":int(pairs["rbytes"]),"write_bytes":int(pairs["wbytes"])})
        except (ValueError,KeyError):
            pass
    rss=None
    for line in (textfile("/proc/self/status") or "").splitlines():
        if line.startswith("VmRSS:"):
            try: rss=int(line.split()[1])*1024
            except (ValueError,IndexError): pass
    try:
        disk=shutil.disk_usage(Path(db).parent)
        disk={"total":disk.total,"free":disk.free}
    except OSError:
        disk=None
    return {"memory_current":mem,"memory_working_set_estimate":max(0,mem-inactive) if mem is not None and inactive is not None else None,
            "memory_peak":numberfile(root/"memory.peak"),"process_rss":rss,"memory_limit":textfile(root/"memory.max"),
            "memory_events":kvfile(root/"memory.events"),"cpu":kvfile(root/"cpu.stat"),"cpu_limit":textfile(root/"cpu.max"),
            "pids":numberfile(root/"pids.current"),"pids_limit":textfile(root/"pids.max"),"io":io,"disk":disk}


def native_stage():
    # Only inspect the known phase argument of the native helper; never expose cmdline.
    try:
        for p in Path("/proc").iterdir():
            if not p.name.isdecimal():
                continue
            try:
                argv=(p/"cmdline").read_bytes().split(b"\0")
            except OSError:
                continue
            if len(argv)>1 and argv[0].endswith(b"/imdb-native") and argv[1] in (b"ratings",b"rated",b"siblings",b"titles"):
                return argv[1].decode("ascii")
    except OSError:
        pass
    return None


def refresh_view(b, now):
    s=b["refresh_scheduler"]
    enabled=b["EPISODE_RATINGS_ENABLED"] and b["REFRESH_ENABLED"]
    if not enabled:
        return {"enabled":False}
    # Only known fields; never return arbitrary keys from persisted state.
    raw=s.diagnostics(b["EPISODE_RATINGS_PATH"])
    phase=raw.get("phase")
    result={"enabled":True,"phase":phase or "unknown","attempts":raw.get("attempts"),
            "max_attempts":s.MAX_ATTEMPTS,"retry_seconds":s.RETRY_SECONDS,
            "schedule":"Monday 04:20 UTC+07","next_weekly_at":s.weekly_slot(now)+7*86400}
    if phase=="retry":
        result["retry_at"]=raw.get("next_at")
    elif phase=="running":
        result["started_at"]=raw.get("next_at")
        if isinstance(raw.get("next_at"),int):
            result["elapsed_seconds"]=max(0,now-raw["next_at"])
        result["native_stage"]=native_stage()
    elif phase=="success" and raw.get("attempts",0)>0:
        result["completed_at"]=raw.get("next_at")
    return result


def snapshot(b):
    now=int(time.time())
    raw=cache_snapshot(b["CACHE"])
    search=cache_snapshot(b["SEARCH_CACHE"],False)
    final=cache_snapshot(b["FINAL_CACHE"])
    with b["RAW_LOCK"]:
        flights={"active":len(b["RAW_FLIGHTS"]),"joined":b["RAW_JOINED"],"fetches":b["RAW_FETCHES"]}
    with b["SEARCH_LOCK"]:
        search_active=len(b["SEARCH_FLIGHTS"])
    with b["FINAL_LOCK"]:
        final_active=len(b["FINAL_FLIGHTS"])
    with LOCK:
        providers={k:dict(v) for k,v in PROVIDERS.items()}
        requests={k:{**v,"buckets":list(v["buckets"])} for k,v in REQUESTS.items()}
        search.update(SEARCH)
        enrich=dict(ENRICH)
        events=list(EVENTS)
        manifest=dict(MANIFEST)
    store=b.get("SOURCE_STORE")
    if store is not None:
        for src in [store.active["primary"],*store.active["secondary"]]:
            if src["id"] in providers:
                providers[src["id"]]["name"]=src["name"]
                providers[src["id"]]["enabled"]=src["enabled"]
        providers={k:v for k,v in providers.items() if k in b["BASES"]}
    for r in requests.values():
        r["mean_ms"]=round(r.pop("sum_ms")/r["count"],2) if r["count"] else None
    enabled=b["EPISODE_RATINGS_ENABLED"]
    ratings=b["episode_ratings"].status(b["EPISODE_RATINGS_PATH"]) if enabled else {"status":"disabled"}
    revision=textfile(Path(b["EPISODE_RATINGS_PATH"]).parent/"deployed-ref")
    if not revision or not re.fullmatch(r"[0-9a-f]{40}",revision):
        revision=None
    return {"version":b["VERSION"],"revision":revision,"timestamp":now,"uptime_seconds":int(time.monotonic()-START),
            "health":"ok","providers":providers,"manifest":manifest,
            "requests":requests,"latency_bucket_upper_ms":BUCKETS,
            "cache":{"raw":raw,"search":search,"final":final,"raw_flights":flights,"search_active":search_active,"final_active":final_active},
            "ratings":{"enabled":enabled,"min_votes":b["EPISODE_RATINGS_MIN_VOTES"],**ratings},
            "identity":b["identity_status"]() if "identity_status" in b else {"enabled":False,"mode":"disabled"},
            "refresh":refresh_view(b,now),"enrichment":enrich,"events":events,"system":system(b["EPISODE_RATINGS_PATH"]),
            "configuration":{"catalog_passthrough":b["CATALOG_PASSTHROUGH_ENABLED"],"chinese_english":b["CHINESE_CATALOG_ENGLISH_META_ENABLED"],
                "chinese_year":b["CHINESE_CATALOG_TITLE_YEAR_ENABLED"],"final_cache":b["FINAL_CACHE_ENABLED"],"ratings":enabled,
                "refresh":enabled and b["REFRESH_ENABLED"],"raw_ttl_seconds":b["TTL_META"],"catalog_ttl_seconds":b["TTL_SEARCH"],
                "search_positive_ttl_seconds":1800,"search_empty_ttl_seconds":300,"final_ttl_seconds":b["FINAL_CACHE_TTL"],
                "enrich_limit":b["CATALOG_ENRICH_LIMIT"],"enrich_workers":b["CATALOG_ENRICH_WORKERS"],"watch_state_owner":"SH",
                "upstream_timeout_seconds":b["TIMEOUT"]}}


class ConsoleServer(ThreadingHTTPServer):
    # One UI thread per active request, bounded to four; never impact addon server.
    daemon_threads=True
    request_queue_size=8
    slots=threading.BoundedSemaphore(4)
    def process_request(self,request,address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request,address)
        except BaseException:
            self.slots.release()
            raise
    def process_request_thread(self,request,address):
        try: super().process_request_thread(request,address)
        finally: self.slots.release()


def handler(bridge):
    class ConsoleHandler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(5)
            super().setup()
        def log_message(self,*args):
            pass
        def send(self,status,body,kind):
            self.send_response(status)
            self.send_header("Content-Type",kind)
            self.send_header("Content-Length",str(len(body)))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("X-Frame-Options","DENY")
            self.send_header("Referrer-Policy","no-referrer")
            self.send_header("Content-Security-Policy","default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(body)
        def do_GET(self):
            if self.headers.get("Host","").lower() not in ("127.0.0.1","127.0.0.1:18124","localhost","localhost:18124"):
                return self.send(403,b"Private console","text/plain")
            path=urlsplit(self.path).path
            if path=="/ui":
                self.send_response(308)
                self.send_header("Location","ui/")
                self.send_header("Content-Length","0")
                self.end_headers()
                return
            if path=="/ui/api/configuration":
                config=bridge.get("RUNTIME_STORE")
                if config is None:
                    return self.send(503,b'{"error":"Runtime configuration unavailable"}',"application/json")
                try:
                    return self.send(200,json.dumps(config.view(),separators=(",",":")).encode(),"application/json")
                except (OSError,ValueError):
                    return self.send(503,b'{"error":"Runtime configuration unavailable"}',"application/json")
            if path=="/ui/api/sources":
                store=bridge.get("SOURCE_STORE")
                if store is None:
                    return self.send(503,b'{"error":"Source management unavailable"}',"application/json")
                try:
                    return self.send(200,json.dumps(store.view(),separators=(",",":")).encode(),"application/json")
                except (OSError,ValueError):
                    return self.send(503,b'{"error":"Source configuration unavailable"}',"application/json")
            if path=="/ui/api/status":
                try:
                    self.send(200,json.dumps(snapshot(bridge),separators=(",",":"),allow_nan=False).encode(),"application/json; charset=utf-8")
                except Exception:
                    self.send(503,b'{"error":"monitoring unavailable"}',"application/json")
                return
            files={"/ui/":("index.html","text/html; charset=utf-8"),"/ui/app.js":("app.js","text/javascript; charset=utf-8"),"/ui/style.css":("style.css","text/css; charset=utf-8"),"/ui/icon.svg":("icon.svg","image/svg+xml")}
            if path in files:
                name,kind=files[path]
                try: body=(ASSETS/name).read_bytes()
                except OSError: return self.send(503,b"UI asset unavailable","text/plain")
                return self.send(200,body,kind)
            self.send(404,b"Not found","text/plain")
        def do_POST(self):
            path=urlsplit(self.path).path
            if path not in ("/ui/api/sources","/ui/api/configuration"):
                return self.send_error(501)
            def reply(code,obj):
                return self.send(code,json.dumps(obj,separators=(",",":")).encode(),"application/json")
            if self.headers.get("Host","").lower() not in ("127.0.0.1:18124","localhost:18124"):
                return reply(403,{"error":"Private console"})
            # Mutations only from a trusted loopback browser origin (SSH tunnel).
            # LAN Homer proxy remains read-only. No cookie or ambient auth.
            if self.headers.get("Origin") not in ("http://127.0.0.1:18124","http://localhost:18124"):
                return reply(403,{"error":"Use the SSH tunnel for configuration changes"})
            store=bridge.get("SOURCE_STORE")
            if store is None or not store.authorized(self.headers.get("Authorization")):
                return reply(401,{"error":"Admin token required"})
            if self.headers.get("Transfer-Encoding") or self.headers.get_content_type()!="application/json":
                return reply(400,{"error":"JSON body required"})
            try:
                size=int(self.headers.get("Content-Length","0"))
                if not 0<size<=16384:
                    return reply(413,{"error":"Invalid request size"})
                body=self.rfile.read(size)
                if len(body)!=size:
                    return reply(400,{"error":"Incomplete request"})
                action=json.loads(body)
                if path=="/ui/api/configuration":
                    config=bridge.get("RUNTIME_STORE")
                    if config is None or not bridge.get("SOURCE_RESTART_ENABLED"):
                        return reply(409,{"error":"Runtime configuration activation unavailable"})
                    lock,expected=config.prepare_apply(action)
                    def restart_config(held=lock):
                        os._exit(0)
                    timer=threading.Timer(0.5,restart_config)
                    timer.daemon=True
                    try:
                        reply(202,{"applying":True,"expected_revision":expected})
                    finally:
                        timer.start()
                    return
                if isinstance(action,dict) and action.get("action")=="apply":
                    if not bridge.get("SOURCE_RESTART_ENABLED"):
                        return reply(409,{"error":"Automatic activation unavailable in this runtime"})
                    lock=store.prepare_apply(action.get("revision"))
                    # Keep lock open through process exit, even if client disconnects.
                    def restart(held=lock):
                        os._exit(0)
                    timer=threading.Timer(0.5,restart)
                    timer.daemon=True
                    try:
                        reply(202,{"applying":True})
                    finally:
                        timer.start()
                    return
                result=store.change(action)
                return reply(200,result)
            except source_config.ConfigError as exc:
                return reply(400,{"error":str(exc)})
            except (OSError,ValueError,TypeError):
                return reply(400,{"error":"Configuration change rejected"})
    return ConsoleHandler


def start(bridge):
    try:
        server=ConsoleServer(("127.0.0.1",PORT),handler(bridge))
    except OSError:
        logging.getLogger("metadata-bridge").warning("Dashboard loopback listener unavailable")
        return None
    threading.Thread(target=server.serve_forever,kwargs={"poll_interval":0.5},name="dashboard",daemon=True).start()
    return server
