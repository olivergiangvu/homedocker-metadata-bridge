"""Local-only follow-up to the four-series Trakt POC. No writes or external API."""
import copy
import json
from collections import Counter
from contextlib import closing
import urllib.request

import bridge
import episode_ratings as er

BASE = "http://127.0.0.1:18123"
SAMPLES = (("Frieren", "tt22248376"), ("One Piece", "tt0388629"))

def get(path):
    with urllib.request.urlopen(BASE + path, timeout=30) as response:
        return json.load(response)

def main():
    health = get("/health")
    status = get("/ratings/status")
    print("Runtime", health.get("version"), "min_votes", status.get("min_votes"))
    if health.get("version") != "1.0.3" or status.get("status") != "ready" or status.get("min_votes") != 20:
        raise SystemExit("Expected v1.0.3 and ready 20-vote index")
    for name, sid in SAMPLES:
        meta = get("/meta/series/" + sid + ".json")["meta"]
        if bridge.ids_of(meta).get("imdb") != sid:
            print(name, "unverified parent")
            continue
        original = copy.deepcopy(meta)
        anime = bridge.is_sh_anime_series(meta, sid)
        baseline = er.enrich(copy.deepcopy(meta), sid, bridge.EPISODE_RATINGS_PATH, 20, anime=anime)
        # Keep all slots in the copy so global duplicate/oversized guards still run.
        trial = copy.deepcopy(meta)
        counts = Counter(er.pair(v) for v in trial["videos"] if isinstance(v, dict))
        by_pair = {}
        with closing(er.connect(bridge.EPISODE_RATINGS_PATH)) as db:
            for row in db.execute("SELECT episode_id,season,episode,year,title,original_title,rating,votes FROM episodes WHERE parent_id=? AND season=1", (sid,)):
                by_pair.setdefault((row["season"], row["episode"]), []).append(row)
        injected = []
        for v in trial["videos"]:
            if not isinstance(v, dict) or er.valid_rating(v.get("rating")):
                continue
            p = er.pair(v)
            rows = by_pair.get(p, [])
            if not p or p[0] != 1 or counts[p] != 1 or len(rows) != 1:
                continue
            row = rows[0]
            if not er.valid_rating(row["rating"]) or (row["votes"] or 0) < 20 or er.episode_ids(v):
                continue
            # Counterfactual only: use local slot ID to test the explicit-ID path.
            # This is NOT independent identity verification. Never apply to live metadata.
            v["_imdbId"] = row["episode_id"]
            injected.append((v, row))
        simulated = er.enrich(trial, sid, bridge.EPISODE_RATINGS_PATH, 20, anime=anime)
        print("\n", name, "anime", anime, "baseline", json.dumps(dict(baseline), sort_keys=True))
        print("Explicit-ID counterfactual", json.dumps(dict(simulated), sort_keys=True))
        recovered = 0
        for v, row in injected:
            ok = er.valid_rating(v.get("rating")) and v.get("ratingSource") == "imdb"
            recovered += bool(ok)
            print(json.dumps({"slot": er.pair(v), "sh_title": v.get("title") or v.get("name"),
                "sh_released": v.get("released") or v.get("airDate"), "imdb_episode": row["episode_id"],
                "imdb_title": row["title"], "imdb_year": row["year"], "votes": row["votes"],
                "simulated_rating": v.get("rating") if ok else None}, ensure_ascii=False))
        assert meta == original
        print("SUMMARY", name, "injected", len(injected), "recovered", recovered)
    print("READ ONLY: hypothetical local IDs; no independent proof and no live ratings changed.")

if __name__ == "__main__":
    main()
