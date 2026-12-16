#!/usr/bin/env python3
"""Read-only live beta audit; execute via docker exec -i, no test container."""
import copy
import json
import os
import statistics
import time
import urllib.request
from contextlib import closing

import episode_ratings as er

BASE = "http://127.0.0.1:18123"
DB = os.environ.get("EPISODE_RATINGS_PATH", "/data/imdb-ratings.sqlite")
MIN_VOTES = int(os.environ.get("EPISODE_RATINGS_MIN_VOTES", "20"))
TITLES = {
    "Breaking Bad": "tt0903747", "Game of Thrones": "tt0944947",
    "Severance": "tt11280740", "The Crown": "tt4786824",
    "The Americans": "tt2149175", "Slow Horses": "tt5875444",
    "Better Call Saul": "tt3032476", "The Sopranos": "tt0141842",
}


def get(path):
    start = time.monotonic()
    with urllib.request.urlopen(BASE + path, timeout=35) as response:
        result = json.load(response)
    return result, (time.monotonic() - start) * 1000


def stripped(meta):
    result = copy.deepcopy(meta)
    for video in result.get("videos") or []:
        if isinstance(video, dict):
            video.pop("rating", None)
    return result


def regular(meta):
    return [v for v in meta.get("videos") or [] if isinstance(v, dict) and er.pair(v)]


def scores(meta):
    return [(v.get("id"), v.get("rating")) for v in regular(meta) if er.valid_rating(v.get("rating"))]


print("Health:", get("/health")[0], flush=True)
print("Index:", get("/ratings/status")[0], flush=True)
manifest = get("/manifest.json")[0]
catalogs = manifest.get("catalogs") or []
searches = [c for c in catalogs if any(e.get("name") == "search" for e in c.get("extra") or [] if isinstance(e, dict))]
print("Catalog count:", len(catalogs), "Search descriptor count:", len(searches), flush=True)
for name, ident in TITLES.items():
    print("\n===", name, "===", flush=True)
    try:
        path = f"/meta/series/{ident}.json"
        meta = get(path)[0]["meta"]
        warm = []
        for _ in range(3):
            _, elapsed = get(path)
            warm.append(elapsed)
        base = stripped(meta)
        timings = []
        result = None
        for _ in range(7):
            result = copy.deepcopy(base)
            start = time.monotonic()
            stats = er.enrich(result, ident, DB, MIN_VOTES)
            timings.append((time.monotonic() - start) * 1000)
            assert stripped(result) == base, "non-rating field changed"
        print(f"HTTP warm median={statistics.median(warm):.2f}ms max={max(warm):.2f}ms", flush=True)
        print(f"Local engine median={statistics.median(timings):.2f}ms max={max(timings):.2f}ms", flush=True)
        print("Rating-only mutation parity: PASS; live/replay scores identical:", scores(meta) == scores(result), flush=True)
        print("Replay counters (includes specials):", dict(stats), flush=True)
        for video in regular(meta):
            if er.valid_rating(video.get("rating")):
                continue
            p = er.pair(video)
            print("Missing:", {k: video.get(k) for k in ("id", "season", "episode", "title", "name", "released", "available", "ids", "_imdbId", "imdb_id") if k in video}, flush=True)
            print("Bridge pair count:", sum(er.pair(v) == p for v in regular(meta)), flush=True)
            with closing(er.connect(DB)) as db:
                rows = db.execute("SELECT episode_id,title,original_title,year,rating,votes FROM episodes WHERE parent_id=? AND season=? AND episode=?", (ident, *p)).fetchall()
                print("IMDb candidates:", [dict(row) for row in rows], flush=True)
    except Exception as exc:
        print("AUDIT ERROR:", type(exc).__name__, flush=True)
print("\nAudit complete.", flush=True)
