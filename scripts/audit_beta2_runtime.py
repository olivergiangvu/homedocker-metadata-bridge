"""Bounded live comparison for Beta 2B; host only, loopback GETs.
Run sequentially after each controlled recreation of the existing service.
No raw metadata or source configuration is written to the result file.
"""
import argparse
import concurrent.futures
import hashlib
import json
import math
import statistics
import time
import urllib.request
import urllib.parse
from pathlib import Path

BASE="http://127.0.0.1:18123"
UI="http://127.0.0.1:18124"
CORE={"tt0903747":62,"tt0944947":73,"tt11280740":19,"tt4786824":60,
      "tt2149175":75,"tt5875444":36,"tt3032476":63,"tt0141842":86}
SHADOW=("tt0388629","tt0988824","tt9335498","tt22248376","tt0434665","tt0903747")
ANIME=("tt43691353","tt2560140","tt9335498","tt12343534","tt22248376","tt21209876","tt0388629")
SAMPLES=tuple(dict.fromkeys((*SHADOW,*CORE,*ANIME,"tt39328047")))

def get(path,base=BASE):
    start=time.perf_counter()
    with urllib.request.urlopen(base+path,timeout=30) as response:
        raw=response.read(8*1024*1024+1)
    if len(raw)>8*1024*1024:
        raise RuntimeError("response too large")
    return json.loads(raw),(time.perf_counter()-start)*1000

def digest(obj):
    return hashlib.sha256(json.dumps(obj,ensure_ascii=True,sort_keys=True,
        separators=(",",":"),allow_nan=False).encode("ascii")).hexdigest()

def rated(v):
    try:
        return not isinstance(v,bool) and 0<float(v)<=10
    except (ValueError,TypeError):
        return False

def metrics():
    return get("/ui/api/status",UI)[0]

def validate_state(mode):
    h,_=get("/health")
    assert h["status"]=="ok"
    assert h["version"]==("1.0.3" if mode=="baseline" else "1.1.0-beta.2a")
    s=metrics()
    assert s["ratings"]["status"]=="ready" and s["ratings"]["min_votes"]==20
    source=get("/ui/api/sources",UI)[0]
    assert not source["pending_restart"] and not source["applying"] and not source["activation_error"]
    if mode!="baseline":
        assert s["identity"]["enabled"]==(mode=="on")
        assert s["identity"]["ratings_applied"]==0
        assert not s["identity"]["trakt_enabled"]
    return s,{"built_at":s["ratings"]["built_at"],"active_revision":source["active_revision"]}

def catalog_probes(catalogs):
    # Keep the sample bounded. Use advertised IDs, never guess source routes.
    def candidates(search):
        for c in catalogs:
            if c.get("type")!="series":
                continue
            extra=c.get("extra") or []
            if any(e.get("isRequired") and e.get("name")!="search" for e in extra):
                continue
            if any(e.get("name")=="search" for e in extra)!=search:
                continue
            yield c
    result={}
    for kind,search in (("catalog",False),("search",True)):
        for c in list(candidates(search))[:3]:
            route="/catalog/series/"+urllib.parse.quote(c["id"],safe="-_.")
            route+=("/search="+urllib.parse.quote("Breaking Bad",safe="") if search else "")+".json"
            payload,elapsed=get(route)
            metas=payload.get("metas")
            assert isinstance(metas,list),("invalid catalog payload",kind)
            if not metas:
                continue
            assert all(isinstance(x,dict) and isinstance(x.get("id"),str) for x in metas)
            # Compare ordered result identities, not volatile artwork/descriptions.
            contract=[(x["id"],x.get("type")) for x in metas]
            result[kind]={"descriptor":digest(c),"identities":digest(contract),
                          "count":len(metas),"first_ms":round(elapsed,3)}
            break
        if kind not in result:
            raise RuntimeError("no nonempty bounded "+kind+" sample")
    print("CATALOG/SEARCH",json.dumps({k:{"count":v["count"],"first_ms":v["first_ms"]} for k,v in result.items()}),flush=True)
    return result

def probe(mode):
    before,state=validate_state(mode)
    manifest,_=get("/manifest.json")
    catalogs=manifest.get("catalogs",[])
    assert len(catalogs)==198
    assert sum(any(e.get("name")=="search" for e in c.get("extra",[])) for c in catalogs)==10
    assert manifest["version"]==("1.0.3" if mode=="baseline" else "1.1.0-beta.2a")
    # A candidate must advertise its own version; all other manifest fields must agree.
    manifest_contract={k:v for k,v in manifest.items() if k!="version"}
    result={"mode":mode,"state":state,"manifest":digest(manifest_contract),"series":{}}
    result["catalog_search"]=catalog_probes(catalogs)
    all_warm=[]
    core_warm=[]
    confirmed_hit_warm=[]
    for sid in SAMPLES:
        path="/meta/series/"+sid+".json"
        first_cache=get("/cache/status")[0]["final"]
        value,cold=get(path)
        pre_repeat=get("/cache/status")[0]["final"]
        meta=value["meta"]
        assert meta.get("id")==sid
        videos=meta["videos"]
        score=digest(value)
        regular=[v for v in videos if isinstance(v.get("season"),int) and v["season"]>0]
        n=sum(rated(v.get("rating")) for v in regular)
        if sid in CORE:
            assert n==len(regular)==CORE[sid],("core coverage",sid,n)
        if sid=="tt39328047":
            assert n==12
        if sid=="tt43691353":
            assert sum(rated(v.get("rating")) for v in regular if v.get("season")==1 and v.get("episode") in range(1,12))==11
        warm=[]
        for _ in range(7):
            v,elapsed=get(path)
            assert digest(v)==score,("within-phase parity",sid)
            warm.append(elapsed)
        post_repeat=get("/cache/status")[0]["final"]
        repeat_hits=post_repeat["hits"]-pre_repeat["hits"]
        repeat_misses=post_repeat["misses"]-pre_repeat["misses"]
        median=statistics.median(warm)
        all_warm.append(median)
        if sid in CORE:
            core_warm.append(median)
        if repeat_hits==7 and repeat_misses==0:
            confirmed_hit_warm.append(median)
        result["series"][sid]={"hash":score,"regular":len(regular),"rated":n,
            "first_ms":round(cold,3),"warm_median_ms":round(median,3),
            "payload_bytes":len(json.dumps(value,ensure_ascii=False,separators=(",",":")).encode("utf-8")),
            "first_hit_delta":pre_repeat["hits"]-first_cache["hits"],
            "repeat_hits":repeat_hits,"repeat_misses":repeat_misses,
            "warm_max_ms":round(max(warm),3)}
        print(mode,sid,json.dumps({k:v for k,v in result["series"][sid].items() if k!="hash"}),flush=True)
    # A bounded four-client repeated-request burst; some series may bypass cache.
    paths=["/meta/series/"+s+".json" for s in SHADOW]*4
    burst_before=get("/cache/status")[0]["final"]
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        times=[]
        for path,(payload,t) in zip(paths,pool.map(get,paths)):
            sid=path.rsplit("/",1)[1].removesuffix(".json")
            assert digest(payload)==result["series"][sid]["hash"],("burst parity",sid)
            times.append(t)
    burst_after=get("/cache/status")[0]["final"]
    result["burst_hits"]=burst_after["hits"]-burst_before["hits"]
    result["burst_misses"]=burst_after["misses"]-burst_before["misses"]
    result["warm_median_ms"]=round(statistics.median(all_warm),3)
    result["core_warm_median_ms"]=round(statistics.median(core_warm),3)
    result["confirmed_hit_series"]=len(confirmed_hit_warm)
    result["confirmed_hit_median_ms"]=round(statistics.median(confirmed_hit_warm),3) if confirmed_hit_warm else None
    result["concurrent_p95_ms"]=round(sorted(times)[math.ceil(len(times)*.95)-1],3)
    if mode=="on":
        end=time.monotonic()+30
        while time.monotonic()<end:
            s=metrics()["identity"]
            if not s["active"] and not s["queued_now"]:
                break
            time.sleep(.25)
        else:
            raise RuntimeError("worker did not drain")
    after,state2=validate_state(mode)
    assert state2==state
    ident=after.get("identity",{})
    events=after["system"].get("memory_events") or {}
    assert not events.get("oom",0) and not events.get("oom_kill",0)
    assert after["system"].get("pids",0)<=64
    if mode=="on":
        assert ident.get("completed",0)>0
        assert not ident.get("failed",0)
        assert ident["queue_bytes"]<=1048576 and ident["cache_bytes"]<=524288
    cache=after["cache"]
    assert sum(cache[k]["max_bytes"] for k in ("raw","search","final"))+(1572864 if mode=="on" else 0)==28*1048576
    result["identity"]=ident
    result["system"]={k:after["system"].get(k) for k in ("memory_current","memory_peak","memory_events","pids")}
    result["final_hits"]=cache["final"]["hits"]-before["cache"]["final"]["hits"]
    print("METRICS",mode,json.dumps({k:result[k] for k in ("warm_median_ms","core_warm_median_ms","confirmed_hit_series","confirmed_hit_median_ms","concurrent_p95_ms","burst_hits","burst_misses","identity","system","final_hits")}),flush=True)
    return result

def compare(b,a):
    assert b["state"]==a["state"],"source or DB snapshot changed"
    assert b["manifest"]==a["manifest"],"manifest changed"
    for kind in ("catalog","search"):
        for field in ("descriptor","identities","count"):
            assert b["catalog_search"][kind][field]==a["catalog_search"][kind][field],("catalog/search parity",kind,field)
    assert b["series"].keys()==a["series"].keys()
    for sid,x in a["series"].items():
        assert x["hash"]==b["series"][sid]["hash"],("cross-phase parity changed",sid)
    print("PARITY PASS",b["mode"],a["mode"],len(a["series"]))
    large=a["series"]["tt0388629"]
    print("LARGE SERIES",a["mode"],json.dumps({
        "payload_bytes":large["payload_bytes"],
        "repeat_hits":large["repeat_hits"],"repeat_misses":large["repeat_misses"],
        "median_ms":large["warm_median_ms"],
        "confirmed_hits":large["repeat_hits"]==7 and large["repeat_misses"]==0
    }))

    print("Warm median target <10ms:",a["warm_median_ms"],"PASS" if a["warm_median_ms"]<10 else "REVIEW")
    # Keep the existing threshold, but collect both modes before evaluating it.
    # Functional/snapshot/identity failures above still abort immediately.

def performance_pass(b,a):
    return all(r["warm_median_ms"]<10 for r in (b,a))

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("mode",choices=("baseline","off","on"))
    p.add_argument("output",type=Path)
    p.add_argument("--baseline",type=Path)
    args=p.parse_args()
    r=probe(args.mode)
    with args.output.open("x") as f:
        json.dump(r,f)
    if args.baseline:
        compare(json.loads(args.baseline.read_text()),r)
