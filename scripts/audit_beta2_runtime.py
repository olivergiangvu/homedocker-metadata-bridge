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
    return s,(s["ratings"]["built_at"],source["active_revision"])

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
    all_warm=[]
    for sid in SAMPLES:
        path="/meta/series/"+sid+".json"
        value,cold=get(path)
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
        all_warm.append(statistics.median(warm))
        result["series"][sid]={"hash":score,"regular":len(regular),"rated":n,
            "first_ms":round(cold,3),"warm_median_ms":round(statistics.median(warm),3),
            "warm_max_ms":round(max(warm),3)}
        print(mode,sid,json.dumps({k:v for k,v in result["series"][sid].items() if k!="hash"}),flush=True)
    # A bounded four-client warm burst, not an exhaustive stress test.
    paths=["/meta/series/"+s+".json" for s in SHADOW]*4
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        times=[]
        for path,(payload,t) in zip(paths,pool.map(get,paths)):
            sid=path.rsplit("/",1)[1].removesuffix(".json")
            assert digest(payload)==result["series"][sid]["hash"],("burst parity",sid)
            times.append(t)
    result["warm_median_ms"]=round(statistics.median(all_warm),3)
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
    if mode=="on":
        assert ident.get("completed",0)>0
        assert not ident.get("failed",0)
        assert ident["queue_bytes"]<=1048576 and ident["cache_bytes"]<=524288
    cache=after["cache"]
    assert sum(cache[k]["max_bytes"] for k in ("raw","search","final"))+(1572864 if mode=="on" else 0)==28*1048576
    result["identity"]=ident
    result["system"]={k:after["system"].get(k) for k in ("memory_current","memory_peak","memory_events","pids")}
    result["final_hits"]=cache["final"]["hits"]-before["cache"]["final"]["hits"]
    print("METRICS",mode,json.dumps({k:result[k] for k in ("warm_median_ms","concurrent_p95_ms","identity","system","final_hits")}),flush=True)
    return result

def compare(b,a):
    assert b["state"]==a["state"],"source or DB snapshot changed"
    assert b["manifest"]==a["manifest"],"manifest changed"
    assert b["series"].keys()==a["series"].keys()
    for sid,x in a["series"].items():
        assert x["hash"]==b["series"][sid]["hash"],("cross-phase parity changed",sid)
    print("PARITY PASS",b["mode"],a["mode"],len(a["series"]))
    print("Warm median target <10ms:",a["warm_median_ms"],"PASS" if a["warm_median_ms"]<10 else "REVIEW")
    # Performance is observational; do not mask a threshold miss.
    if a["warm_median_ms"]>=10:
        raise SystemExit("PERFORMANCE REVIEW REQUIRED")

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
