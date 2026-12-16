#!/usr/bin/env python3
"""Bounded read-only live coverage audit; run inside the existing Bridge container."""
import collections
import datetime as dt
import json
import re
import sqlite3
import urllib.error
import urllib.request

import episode_ratings as er

BASE = "http://127.0.0.1:18123"
DB = "/data/imdb-ratings.sqlite"
LIMIT = 24
TODAY = dt.datetime.now(dt.timezone.utc).date()


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=12) as response:
        return json.load(response)


def main():
    status = get("/ratings/status")
    assert status["status"] == "ready" and status["enabled"], status
    min_votes = status["min_votes"]
    counts = collections.Counter()
    with er.connect(DB) as db:
        # Recent series with generic IMDb titles, bounded and varied by size.
        sample = db.execute("""
            SELECT parent_id, COUNT(*) AS n, MAX(year) AS y
            FROM episodes
            WHERE votes >= ? AND year BETWEEN ? AND ?
              AND (title LIKE 'Episode #%._%' OR original_title LIKE 'Episode #%._%')
            GROUP BY parent_id HAVING n BETWEEN 3 AND 100
            ORDER BY y DESC, parent_id DESC LIMIT ?
        """, (min_votes, TODAY.year - 4, TODAY.year, LIMIT)).fetchall()
        parents = list(dict.fromkeys(["tt39328047"] + [r["parent_id"] for r in sample]))
        print("Policy min_votes =", min_votes, "sample =", len(parents), flush=True)
        for sid in parents:
            rows = db.execute("SELECT * FROM episodes WHERE parent_id=?", (sid,)).fetchall()
            by_pair = collections.defaultdict(list)
            for row in rows:
                by_pair[row["season"], row["episode"]].append(row)
            try:
                meta = get("/meta/series/" + sid + ".json").get("meta") or {}
            except (OSError, ValueError, urllib.error.URLError):
                counts["upstream_unavailable"] += 1
                print(sid, "SKIP upstream unavailable", flush=True)
                continue
            videos = meta.get("videos") or []
            if not isinstance(videos, list):
                counts["upstream_unavailable"] += 1
                continue
            pairs = collections.Counter(er.pair(v) for v in videos if isinstance(v, dict))
            checked = missing = mismatch = native = 0
            for v in videos:
                if not isinstance(v, dict):
                    continue
                p = er.pair(v)
                if not p or pairs[p] != 1 or v.get("available") is False:
                    continue
                candidates = by_pair.get(p, ())
                if len(candidates) != 1:
                    continue
                row = candidates[0]
                try:
                    released = dt.date.fromisoformat(str(v.get("released") or v.get("airDate") or "")[:10])
                except ValueError:
                    continue
                if released > TODAY or row["year"] != released.year:
                    continue
                if v.get("id") != f"{sid}:{p[0]}:{p[1]}":
                    continue
                ids = er.episode_ids(v)
                if ids and ids != {row["episode_id"]}:
                    continue
                # Use an independent narrow oracle for the original failure:
                # Episode N (provider) and Episode #S.N (IMDb).
                title = v.get("title") or v.get("name") or ""
                if not isinstance(title, str) or not re.fullmatch(r"episode\s+0*" + str(p[1]), title.strip(), re.I):
                    continue
                expected_title = f"episode #{p[0]}.{p[1]}"
                if not any(isinstance(t, str) and t.strip().casefold() == expected_title
                           for t in (row["title"], row["original_title"])):
                    continue
                if not er.valid_rating(row["rating"]) or row["votes"] is None or row["votes"] < min_votes:
                    continue
                if er.valid_rating(v.get("rating")) and v.get("ratingSource") != "imdb":
                    native += 1
                    continue
                checked += 1
                if not er.valid_rating(v.get("rating")):
                    missing += 1
                elif v.get("ratingSource") != "imdb" or abs(float(v["rating"]) - float(row["rating"])) > 1e-8:
                    mismatch += 1
            counts["checked"] += checked
            counts["missing"] += missing
            counts["mismatch"] += mismatch
            counts["native_preserved"] += native
            counts["series_checked"] += bool(checked)
            counts["non_doctor_series_checked"] += bool(checked and sid != "tt39328047")
            print(sid, "checked", checked, "missing", missing, "mismatch", mismatch,
                  "native", native, flush=True)
    print("SUMMARY", json.dumps(dict(counts), sort_keys=True), flush=True)
    if min_votes != 1:
        print("NOTE: explicit votes threshold still excludes ratings below", min_votes)
    if counts["missing"] or counts["mismatch"]:
        raise SystemExit("FAIL: expected eligible ratings missing or incorrect")
    if counts["non_doctor_series_checked"] < 3:
        raise SystemExit("INCONCLUSIVE: fewer than three independent generic-title series checked")
    print("PASS: sampled independent generic-title series match local IMDb ratings")


if __name__ == "__main__":
    main()
