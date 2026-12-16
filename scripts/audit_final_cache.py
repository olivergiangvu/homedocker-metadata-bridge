#!/usr/bin/env python3
"""Compare warm cache latency and response parity on the existing Bridge."""
import json
import statistics
import time
import urllib.request

BASE = "http://127.0.0.1:18123"
TITLES = {
    "Breaking Bad": ("tt0903747", 62, 121.76),
    "Game of Thrones": ("tt0944947", 73, 141.20),
    "Severance": ("tt11280740", 19, 38.51),
    "The Crown": ("tt4786824", 60, 53.95),
    "The Americans": ("tt2149175", 75, 63.19),
    "Slow Horses": ("tt5875444", 36, 36.53),
    "Better Call Saul": ("tt3032476", 63, 72.56),
    "The Sopranos": ("tt0141842", 86, 68.85),
}

def get(path):
    start = time.monotonic()
    with urllib.request.urlopen(BASE + path, timeout=35) as response:
        value = json.load(response)
    return value, (time.monotonic() - start) * 1000

def valid(value):
    try:
        return not isinstance(value, bool) and 0 < float(value) <= 10
    except (TypeError, ValueError):
        return False

health = get("/health")[0]
index = get("/ratings/status")[0]
manifest = get("/manifest.json")[0]
catalogs = manifest.get("catalogs") or []
searches = [c for c in catalogs if any(e.get("name") == "search" for e in c.get("extra") or [] if isinstance(e, dict))]
print("Health:", health, flush=True)
print("Index:", index, flush=True)
print("Catalogs:", len(catalogs), "Search descriptors:", len(searches), flush=True)
print("Cache before:", get("/cache/status")[0], flush=True)
results = []
for name, (ident, expected, previous) in TITLES.items():
    path = f"/meta/series/{ident}.json"
    try:
        before = get("/cache/status")[0]["final"]
        payload, first = get(path)
        videos = (payload.get("meta") or {}).get("videos") or []
        regular = [v for v in videos if isinstance(v.get("season"), int) and v["season"] > 0]
        rated = [v for v in regular if valid(v.get("rating"))]
        times = []
        parity = True
        for _ in range(7):
            again, elapsed = get(path)
            times.append(elapsed)
            parity = parity and again == payload
        median = statistics.median(times)
        after = get("/cache/status")[0]["final"]
        hits = after["hits"] - before["hits"]
        results.append((previous, median))
        print(f"{name}: regular={len(regular)} expected={expected} rated={len(rated)} first={first:.1f}ms warm={median:.2f}ms max={max(times):.2f}ms prior={previous:.2f}ms parity={parity} final_hit_delta={hits}", flush=True)
        for v in regular:
            if not valid(v.get("rating")):
                print(f"  Missing S{v.get('season')}E{v.get('episode')} {v.get('title')}", flush=True)
    except Exception as exc:
        print(name, "ERROR", type(exc).__name__, flush=True)
if results:
    print("Median of per-title warm medians (prior/new):", round(statistics.median(r[0] for r in results), 2), round(statistics.median(r[1] for r in results), 2), "ms", flush=True)
print("Cache after:", get("/cache/status")[0], flush=True)
print("Audit complete. Timing comparison is observational, not a controlled A/B test.", flush=True)
