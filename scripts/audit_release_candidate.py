#!/usr/bin/env python3
"""Small read-only mixed-workload release check. No prewarm or extra container."""
import concurrent.futures
import json
import statistics
import time
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:18123"

def get(path):
    start = time.monotonic()
    with urllib.request.urlopen(BASE + path, timeout=35) as response:
        payload = json.load(response)
    return payload, (time.monotonic() - start) * 1000

def show(label, data):
    print(label, json.dumps(data, ensure_ascii=False), flush=True)

health = get("/health")[0]
manifest = get("/manifest.json")[0]
catalogs = manifest.get("catalogs", [])
searches = [c for c in catalogs if any(e.get("name") == "search" for e in c.get("extra") or [] if isinstance(e, dict))]
show("Health", health)
show("Manifest counts", {"catalogs": len(catalogs), "search": len(searches)})
show("Index", get("/ratings/status")[0])
show("Cache before", get("/cache/status")[0])

# Pick one real mirrored series search descriptor; do not issue all ten searches.
search = next((c for c in searches if c.get("type") == "series" and str(c.get("id","")).startswith("hd-") and not any(e.get("isRequired") and e.get("name") != "search" for e in c.get("extra",[]) if isinstance(e,dict))), None)
paths = ["/meta/series/tt0903747.json", "/meta/series/tt0944947.json"]
if search:
    paths.append("/catalog/series/" + urllib.parse.quote(search["id"], safe="-_.") + "/search=" + urllib.parse.quote("Breaking Bad", safe="") + ".json")
else:
    print("SKIP: no eligible mirrored series search descriptor", flush=True)

catalog = next((c for c in catalogs if str(c.get("id","")).startswith("hd-") and c.get("type") in ("movie","series") and not any(e.get("isRequired") for e in c.get("extra",[]) if isinstance(e,dict))), None)
if catalog:
    paths.append("/catalog/" + catalog["type"] + "/" + urllib.parse.quote(catalog["id"], safe="-_.") + ".json")
else:
    print("SKIP: no eligible ordinary catalog descriptor", flush=True)

for path in paths:
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            batch = list(pool.map(get, [path] * 3))
        payload = batch[0][0]
        parity = all(x[0] == payload for x in batch)
        times = [x[1] for x in batch]
        warm, elapsed = get(path)
        if "meta" in payload:
            videos = payload["meta"].get("videos") or []
            regular = [v for v in videos if isinstance(v.get("season"),int) and v["season"] > 0]
            source_count = sum(v.get("ratingSource") == "imdb" for v in regular)
            show("Series", {"id": payload["meta"].get("id"), "regular":len(regular),"imdb_attributed":source_count, "parallel_ms":[round(t,2) for t in times],"warm_ms":round(elapsed,2),"parity":parity and payload==warm})
        else:
            show("Search" if "/search=" in path else "Catalog", {"items":len(payload.get("metas") or []),"parallel_ms":[round(t,2) for t in times],"warm_ms":round(elapsed,2),"parity":parity and payload==warm})
    except Exception as exc:
        show("ERROR", {"kind": "detail" if "/meta/" in path else "catalog/search", "error":type(exc).__name__})
show("Cache after", get("/cache/status")[0])
print("Read-only sample; not full catalog parity or production stress test.", flush=True)
