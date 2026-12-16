#!/usr/bin/env python3
"""Read-only managed configuration migration audit; baseline is the accepted live beta.4."""
import collections
import copy
import json
import statistics
import sys
import time
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:18123"
FLOORS = {"tt22248376":38, "tt0388629":572, "tt9335498":62, "tt0988824":404}

def get(path):
    t = time.monotonic()
    with urllib.request.urlopen(BASE + path, timeout=20) as res:
        return json.load(res), (time.monotonic()-t)*1000

def rated(v):
    try:
        return not isinstance(v.get("rating"), bool) and 0 < float(v["rating"]) <= 10
    except (KeyError, TypeError, ValueError):
        return False

def counts(payload):
    return collections.Counter(v.get("ratingSource") or "native"
        for v in payload["meta"]["videos"] if rated(v))

def without_ratings(payload):
    result = copy.deepcopy(payload)
    for v in result["meta"]["videos"]:
        v.pop("rating", None)
        v.pop("ratingSource", None)
    return result

def fetch_qualified(sid, floor):
    route = "/meta/series/" + sid + ".json"
    payload, cold = get(route)
    if sum(counts(payload).values()) < floor:
        print("RETRY", sid, "rated", sum(counts(payload).values()), flush=True)
        time.sleep(65)
        payload, cold = get(route)
    assert sum(counts(payload).values()) >= floor, "coverage regression " + sid
    return payload, cold

def main():
    mode, filename = sys.argv[1:]
    assert mode in ("baseline", "candidate")
    manifest = get("/manifest.json")[0]
    assert manifest["version"] == ("1.1.0-beta.4" if mode=="baseline" else "1.1.0-beta.5")
    manifest.pop("version")
    if mode == "baseline":
        snap = {"manifest":manifest, "series":{}}
        for sid, floor in FLOORS.items():
            payload, elapsed = fetch_qualified(sid, floor)
            snap["series"][sid] = payload
            print("BASELINE", sid, dict(counts(payload)), round(elapsed,2), flush=True)
        Path(filename).write_text(json.dumps(snap))
        return
    snap = json.loads(Path(filename).read_text())
    assert manifest == snap["manifest"], "manifest changed apart from version"
    total = 0
    for sid, floor in FLOORS.items():
        payload, cold = fetch_qualified(sid, floor)
        old = snap["series"][sid]
        assert without_ratings(old) == without_ratings(payload), "non-rating metadata changed " + sid
        for a,b in zip(old["meta"]["videos"],payload["meta"]["videos"]):
            if rated(a):
                assert rated(b), "previous rating missing " + sid
                # Preserve local IMDb and native values. External provider scores
                # may legitimately change; source must remain valid and not downgrade.
                prior, current = a.get("ratingSource"), b.get("ratingSource")
                if prior in ("trakt","tmdb"):
                    assert current in (("imdb","trakt") if prior=="trakt" else ("imdb","trakt","tmdb"))
                else:
                    assert prior == current and a["rating"] == b["rating"], "local/native rating changed " + sid
        before = get("/cache/status")[0]["final"]["hits"]
        warm = []
        for _ in range(5):
            again, elapsed = get("/meta/series/"+sid+".json")
            assert payload == again, "warm response parity " + sid
            warm.append(elapsed)
        hits = get("/cache/status")[0]["final"]["hits"] - before
        assert hits >= 5, "warm cache miss " + sid
        sources = counts(payload)
        total += sum(sources.values())
        print("MANAGED", sid, json.dumps(dict(rated=sum(sources.values()), sources=dict(sources),
              cold_ms=round(cold,2), warm_median_ms=round(statistics.median(warm),2),
              hits=hits, non_rating_parity=True)), flush=True)
    print("MANAGED COVERAGE PASS", total, "rated episodes; manifest and metadata parity PASS", flush=True)

if __name__ == "__main__":
    main()
