"""Local-only layout diagnostic; never applies a rating or writes a mapping."""
import datetime as dt
import json
import urllib.request
from collections import Counter, defaultdict
from contextlib import closing

import bridge
import episode_ratings as er

BASE = "http://127.0.0.1:18123"
SID = "tt0388629"
TODAY = dt.datetime.now(dt.timezone.utc).date()

def get(path):
    with urllib.request.urlopen(BASE + path, timeout=30) as response:
        return json.load(response)

def release(v):
    try:
        return dt.date.fromisoformat(str(v.get("released") or v.get("airDate"))[:10])
    except (ValueError, TypeError):
        return None

def main():
    status = get("/ratings/status")
    if get("/health").get("version") != "1.0.3" or status.get("status") != "ready" or status.get("min_votes") != 20:
        raise SystemExit("Expected v1.0.3 with ready 20-vote index")
    meta = get("/meta/series/" + SID + ".json")["meta"]
    if bridge.ids_of(meta).get("imdb") != SID:
        raise SystemExit("Unverified SH-derived parent")
    videos = [v for v in meta.get("videos", []) if isinstance(v, dict)]
    if len(videos) > 20000:
        raise SystemExit("Oversized sample")
    with closing(er.connect(bridge.EPISODE_RATINGS_PATH)) as db:
        rows = [dict(r) for r in db.execute(
            "SELECT episode_id,season,episode,title,original_title,year,rating,votes FROM episodes WHERE parent_id=? LIMIT 20001", (SID,))]
    if not rows or len(rows)>20000:
        raise SystemExit("Missing or oversized IMDb parent")
    if any(er.pair(r) is None or er.pair(r)[0] != 1 for r in rows):
        raise SystemExit("IMDb layout changed; review before using absolute-slot hypothesis")
    by_pair = defaultdict(list)
    by_title = defaultdict(set)
    by_id = defaultdict(list)
    for row in rows:
        p = er.pair(row)
        by_pair[p].append(row)
        by_id[row["episode_id"]].append(row)
        for name in (row["title"], row["original_title"]):
            key = er.title_key(name)
            if key:
                by_title[key].add(row["episode_id"])
    groups = defaultdict(list)
    counts = Counter(er.pair(v) for v in videos)
    sh_titles = Counter(er.title_key(v.get("title") or v.get("name")) for v in videos if er.pair(v))
    for v in videos:
        p = er.pair(v)
        if p:
            groups[p[0]].append(v)
    imdb_slots = sorted(p[1] for p in by_pair)
    print("IMDb range", imdb_slots[0], imdb_slots[-1], "unique slots", len(imdb_slots),
          "ambiguous slots", sum(len(v)>1 for v in by_pair.values()),
          "holes", imdb_slots[-1]-imdb_slots[0]+1-len(imdb_slots))
    print("SH non-positive or malformed slots", counts[None],
          "duplicate positive slots", sum(n for p,n in counts.items() if p and n>1))
    total = Counter()
    prefix = 0
    for s,vs in sorted(groups.items()):
        vs.sort(key=lambda v:er.pair(v)[1])
        ns = [er.pair(v)[1] for v in vs]
        offsets = Counter()
        number_offsets = Counter()
        c = Counter()
        anchors = []
        for i,v in enumerate(vs,1):
            p = er.pair(v)
            n = p[1]
            d = release(v)
            key = er.title_key(v.get("title") or v.get("name"))
            explicit = er.episode_ids(v)
            candidate = None
            evidence = None
            if counts[p] != 1:
                c["duplicate_slot"] += 1
                continue
            if not d or d > TODAY or v.get("available") is False:
                c["not_eligible_airing"] += 1
                continue
            c["aired_unique_sh_slots"] += 1
            if explicit:
                if len(explicit)==1 and len(by_id.get(next(iter(explicit)),[]))==1:
                    candidate = by_id[next(iter(explicit))][0]
                    evidence = "explicit_id"
                else:
                    c["explicit_id_conflict_or_missing"] += 1
                    continue
            elif key and sh_titles[key]==1 and len(by_title.get(key,set()))==1:
                eid = next(iter(by_title[key]))
                if len(by_id[eid])==1:
                    candidate = by_id[eid][0]
                    evidence = "unique_named_title"
            if candidate:
                cp = er.pair(candidate)
                if len(by_pair[cp])!=1 or candidate["year"]!=d.year:
                    c["anchor_year_or_slot_conflict"] += 1
                    continue
                absolute = cp[1]
                ordinal = prefix+i
                offsets[absolute-ordinal] += 1
                number_offsets[absolute-n] += 1
                c[evidence] += 1
                if absolute==ordinal:
                    c["ordinal_agrees"] += 1
                if absolute==n:
                    c["number_agrees"] += 1
                anchors.append({"sh_slot":list(p),"imdb_slot":list(cp),"imdb_episode":candidate["episode_id"],
                                "ordinal_hypothesis":ordinal,"evidence":evidence})
            else:
                c["unanchored"] += 1
            # Hypothetical lookup for diagnostics, never identity evidence.
            rr = by_pair.get((1,prefix+i),[])
            if len(rr)==1 and rr[0]["year"]==d.year:
                c["ordinal_unique_year_agrees"] += 1
                if (not er.valid_rating(v.get("rating")) and er.valid_rating(rr[0]["rating"])
                        and (rr[0]["votes"] or 0)>=20 and
                        (not explicit or explicit=={rr[0]["episode_id"]})):
                    c["ordinal_unrated_potential_not_verified"] += 1
        print("SEASON", s, json.dumps({"count":len(vs),"sh_number_range":[ns[0],ns[-1]],
            "local_numbers_contiguous_from_1":ns==list(range(1,len(vs)+1)),
            "ordinal_hypothesis_range":[prefix+1,prefix+len(vs)],
            "ordinal_anchor_offsets":dict(offsets),"episode_number_anchor_offsets":dict(number_offsets),
            "counts":dict(c),"first_last_anchors":anchors[:1]+anchors[-1:] if len(anchors)>1 else anchors},
            ensure_ascii=False,sort_keys=True))
        total.update(c)
        prefix += len(vs)
    print("TOTAL",json.dumps(dict(total),sort_keys=True))
    print("Regular SH rows",prefix,"IMDb rows",len(rows))
    print("READ ONLY: ordinal candidates and title anchors are diagnostic only; no mapping or rating applied.")

if __name__=="__main__":
    main()
