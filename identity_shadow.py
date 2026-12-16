"""Alpha 1: offline, read-only episode identity proposals. Never enrich metadata.

This module is deliberately NOT imported by bridge.py or packaged in its image.
A unique title in the compact IMDb snapshot is not proof of global uniqueness.
"""
import datetime as dt
import json
import re
import time
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing

import episode_ratings as er

MAX_ROWS = 20000
MAX_TITLE = 1024

def key(value):
    if not isinstance(value, str) or len(value) > MAX_TITLE:
        return ""
    k = er.title_key(value)
    if re.fullmatch(r"(?:s\s*\d+\s*e\s*\d+|\d+(?:\s+\d+)+)", k):
        return ""
    return k

def explicit_ids(v):
    ids = er.episode_ids(v)
    x = v.get("imdbId")
    if isinstance(x, str) and er.IMDB_ID.fullmatch(x):
        ids.add(x)
    return ids

def release_day(v):
    try:
        return dt.date.fromisoformat(str(v.get("released") or v.get("airDate") or "")[:10])
    except (ValueError, TypeError):
        return None

def qualified(row, min_votes):
    votes = row.get("votes")
    return type(votes) is int and votes >= min_votes and er.valid_rating(row.get("rating"))

def propose(meta, sid, rows, *, today, min_votes=20):
    """Return candidate evidence and counters, never modify inputs.

    rows must be the entire bounded parent query (including ambiguity siblings).
    All title-only proposals require independent review; even explicit candidates
    are not applied in Alpha 1. Conservative claims include rated and special
    slots, conflicting IDs and all matching title records, not just candidates.
    """
    stats = Counter()
    proposals = []
    if not isinstance(sid, str) or not er.IMDB_ID.fullmatch(sid) or not isinstance(meta, dict):
        return proposals, Counter(parent_conflict=1)
    if meta.get("id") != sid or explicit_ids(meta) != {sid}:
        return proposals, Counter(parent_conflict=1)
    videos = meta.get("videos")
    if not isinstance(videos, list) or not isinstance(rows, list):
        return proposals, Counter(invalid_input=1)
    if len(videos) > MAX_ROWS or len(rows) > MAX_ROWS:
        return proposals, Counter(oversized_series=1)
    if type(min_votes) is not int or min_votes < 20:
        return proposals, Counter(invalid_policy=1)
    # Scoped to a single proposal run: never retain provider titles across requests.
    normalized = {}
    def cached_key(value):
        if not isinstance(value, str) or len(value) > MAX_TITLE:
            return ""
        if value not in normalized:
            normalized[value] = key(value)
        return normalized[value]
    by_id, by_slot, by_title = defaultdict(list), defaultdict(list), defaultdict(set)
    row_slots = {}
    for row in rows:
        eid = row.get("episode_id")
        if row.get("parent_id") != sid or not isinstance(eid, str) or not er.IMDB_ID.fullmatch(eid) or eid == sid:
            return [], Counter(row_parent_or_id_conflict=1)
        by_id[eid].append(row)
        ip = er.pair(row)
        row_slots[eid] = ip
        by_slot[ip].append(row)
        for name in (row.get("title"), row.get("original_title")):
            k = cached_key(name)
            if k:
                by_title[k].add(eid)
    facts = [None if not isinstance(v, dict) else (
        er.pair(v), cached_key(v.get("title") or v.get("name")),
        explicit_ids(v), er.valid_rating(v.get("rating")),
    ) for v in videos]
    pairs = Counter(f[0] for f in facts if f is not None)
    names = Counter(f[1] for f in facts if f is not None)
    # Track ownership in O(rows + videos), even for pathological repeated
    # titles or duplicate slots. -1 denotes competing claimants.
    claims = {}
    title_owner = {}
    rated_owner = {}
    def claim(eid, owner):
        previous = claims.setdefault(eid, owner)
        if previous != owner:
            claims[eid] = -1
    def owner_for(owners, value, i):
        previous = owners.setdefault(value, i)
        if previous != i:
            owners[value] = -1
    for i, fact in enumerate(facts):
        if fact is None:
            continue
        p, k, ids, rated = fact
        if k:
            owner_for(title_owner, k, i)
        for eid in ids:
            claim(eid, i)
        if p and rated:
            owner_for(rated_owner, p, i)
    for k, owner in title_owner.items():
        for eid in by_title.get(k, ()):
            claim(eid, owner)
    for p, owner in rated_owner.items():
        for row in by_slot.get(p, ()):
            claim(row["episode_id"], owner)
    for i, v in enumerate(videos):
        if not isinstance(v, dict):
            stats["invalid_video"] += 1
            continue
        p, k, ids, rated = facts[i]
        if rated:
            stats["existing_rating_preserved"] += 1
            continue
        if not p or pairs[p] != 1:
            stats["invalid_or_duplicate_slot"] += 1
            continue
        if v.get("id") != f"{sid}:{p[0]}:{p[1]}":
            stats["canonical_id_conflict"] += 1
            continue
        d = release_day(v)
        if not d or d > today or v.get("available") is False:
            stats["unverified_or_future_airing"] += 1
            continue
        title_ids = by_title.get(k, set())
        if len(ids) > 1 or sid in ids:
            stats["explicit_id_conflict"] += 1
            continue
        if ids:
            eid = next(iter(ids))
            if title_ids and title_ids != {eid}:
                stats["explicit_title_conflict"] += 1
                continue
            method = "explicit_id"
        elif k and names[k] == 1 and len(title_ids) == 1:
            eid = next(iter(title_ids))
            method = "title_year_review"
        else:
            stats["no_unique_named_identity"] += 1
            continue
        rr = by_id.get(eid, [])
        if len(rr) != 1:
            stats["missing_or_ambiguous_imdb_id"] += 1
            continue
        row = rr[0]
        ip = row_slots[eid]
        if not ip or len(by_slot[ip]) != 1 or row.get("year") != d.year:
            stats["imdb_slot_or_year_conflict"] += 1
            continue
        if claims.get(eid) != i:
            stats["competing_sh_identity"] += 1
            continue
        if not qualified(row, min_votes):
            stats["no_qualified_rating"] += 1
            continue
        proposals.append({"video_id": v["id"], "sh_slot": p, "imdb_slot": ip,
                          "episode_id": eid, "evidence": method})
        stats["candidate_" + method] += 1
        stats["cross_slot" if ip != p else "same_slot"] += 1
    return proposals, stats


def audit(reference=None):
    """Existing-container stdin probe. Optional exact paired A/B on identical inputs."""
    import statistics
    import resource
    import urllib.request
    import bridge
    base = "http://127.0.0.1:18123"
    def get(path):
        with urllib.request.urlopen(base + path, timeout=30) as response:
            raw = response.read(8*1024*1024 + 1)
            if len(raw) > 8*1024*1024:
                raise ValueError("oversized local payload")
            return json.loads(raw)
    health = get("/health")
    status = get("/ratings/status")
    if health.get("version") != "1.0.3" or status.get("status") != "ready" or status.get("min_votes") != 20:
        raise SystemExit("Expected v1.0.3 and ready 20-vote index")
    samples = (
        ("One Piece","tt0388629"), ("Frieren","tt22248376"),
        ("Overgeared","tt43691353"), ("Doctor X","tt39328047"),
        ("Attack on Titan","tt2560140"), ("Demon Slayer","tt9335498"),
        ("Jujutsu Kaisen","tt12343534"), ("Solo Leveling","tt21209876"),
        ("Breaking Bad","tt0903747"), ("The Sopranos","tt0141842"),
        ("The Terminal List","tt11712058"),
        ("Naruto Shippuden","tt0988824"), ("Bleach","tt0434665"),
    )
    total = Counter()
    checked = 0
    one_piece = False
    ab_checked = 0
    today = dt.datetime.now(dt.timezone.utc).date()
    for label,sid in samples:
        try:
            meta = get("/meta/series/"+sid+".json")["meta"]
            if bridge.ids_of(meta).get("imdb") != sid:
                print(label,"SKIP unverified parent")
                continue
            before = json.dumps(meta,sort_keys=True,ensure_ascii=False)
            t = time.monotonic()
            with closing(er.connect(bridge.EPISODE_RATINGS_PATH)) as db:
                rows = [dict(row) for row in db.execute(
                    "SELECT parent_id,episode_id,season,episode,title,original_title,year,rating,votes "
                    "FROM episodes WHERE parent_id=? LIMIT ?", (sid,MAX_ROWS+1))]
            db_ms = (time.monotonic()-t)*1000
            t = time.monotonic()
            proposals, stats = propose(meta,sid,rows,today=today)
            match_ms = (time.monotonic()-t)*1000
            if reference is not None:
                old_ms, new_ms = [], []
                # Alternate order to reduce warm-cache/order effects.
                for i in range(4):
                    for fn, times in (((reference, old_ms), (propose, new_ms)) if i%2==0
                                      else ((propose, new_ms), (reference, old_ms))):
                        t = time.monotonic()
                        result = fn(meta,sid,rows,today=today)
                        times.append((time.monotonic()-t)*1000)
                        if result != (proposals,stats):
                            raise SystemExit("FAIL: candidate or counter parity: "+label)
                om,nm = statistics.median(old_ms),statistics.median(new_ms)
                print("AB",label,"parity PASS","old_median_ms",round(om,2),
                      "new_median_ms",round(nm,2),"speedup",round(om/nm,2) if nm else None)
                ab_checked += 1
            assert before == json.dumps(meta,sort_keys=True,ensure_ascii=False), "metadata mutation"
            assert len({p["video_id"] for p in proposals}) == len(proposals)
            assert len({p["episode_id"] for p in proposals}) == len(proposals)
            if any(stats[x] for x in ("parent_conflict","row_parent_or_id_conflict","oversized_series","invalid_input","invalid_policy")):
                print(label,"SKIP",dict(stats))
                continue
            checked += 1
            one_piece |= label=="One Piece"
            total.update(stats)
            print(label,json.dumps(dict(stats),sort_keys=True),"db_ms",round(db_ms,2),"match_ms",round(match_ms,2))
            for p in proposals[:3]:
                print("CANDIDATE",json.dumps(p,sort_keys=True))
        except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as exc:
            print(label,"SKIP",type(exc).__name__)
    end = get("/ratings/status")
    if end.get("built_at") != status.get("built_at"):
        raise SystemExit("INCONCLUSIVE: rating snapshot changed during audit")
    print("TOTAL",json.dumps(dict(total),sort_keys=True),"series_checked",checked)
    if not one_piece or checked < 8:
        raise SystemExit("INCONCLUSIVE: insufficient live sample")
    if reference is not None:
        print("AB_SUMMARY", "series", ab_checked, "of", len(samples),
              "peak_process_rss_kib", resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        if ab_checked != len(samples):
            raise SystemExit("INCONCLUSIVE: incomplete A/B sample")
    print("SHADOW ONLY: no new rating applied; candidates require independent qualification.")

if __name__ == "__main__":
    audit()
