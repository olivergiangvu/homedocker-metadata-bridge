"""Bounded live read-only anime audit; run inside existing bridge container."""
import copy
import datetime as dt
import json
import sys
from collections import Counter
from contextlib import closing
import urllib.request
import bridge
import episode_ratings as er

BASE="http://127.0.0.1:18123"
OVER="tt43691353"
SAMPLES=(OVER,"tt2560140","tt9335498","tt12343534","tt22248376","tt21209876","tt0388629")
today=dt.datetime.now(dt.timezone.utc).date()
def get(path):
    with urllib.request.urlopen(BASE+path,timeout=30) as response:
        return json.load(response)
status=get("/ratings/status")
assert status["enabled"] and status["status"]=="ready" and status["min_votes"]==20
expected_version=sys.argv[1] if len(sys.argv)>1 else "1.0.3"
assert expected_version in ("1.0.3","1.1.0-beta.2a")
assert get("/health")["version"]==expected_version
def strip(meta):
    m=copy.deepcopy(meta)
    for v in m.get("videos") or []:
        if isinstance(v,dict):
            v.pop("rating",None)
            v.pop("ratingSource",None)
    return m
totals=Counter()
with closing(er.connect(bridge.EPISODE_RATINGS_PATH)) as db:
    for sid in SAMPLES:
        try:
            raw=bridge.get_metadata("sh","series",sid)
            meta=get("/meta/series/"+sid+".json")["meta"]
        except Exception as exc:
            print(sid,"unavailable",type(exc).__name__)
            totals["unavailable"]+=1
            continue
        if not isinstance(raw,dict) or bridge.ids_of(raw).get("imdb")!=sid or not bridge.is_sh_anime_series(raw,sid):
            print(sid,"not a verified SH anime sample")
            totals["unverified_sample"]+=1
            continue
        assert bridge.ids_of(meta).get("imdb")==sid
        assert strip(raw)==strip(meta), "Non-rating metadata changed: "+sid
        pairs=Counter(er.pair(v) for v in raw.get("videos",[]) if isinstance(v,dict))
        by_pair={}
        for row in db.execute("SELECT episode_id,season,episode,title,original_title,year,rating,votes FROM episodes WHERE parent_id=?",(sid,)):
            by_pair.setdefault((row["season"],row["episode"]),[]).append(row)
        c=Counter()
        for old,new in zip(raw.get("videos",[]),meta.get("videos",[])):
            if not isinstance(old,dict):
                continue
            if er.valid_rating(old.get("rating")):
                assert old.get("rating")==new.get("rating") and old.get("ratingSource")==new.get("ratingSource"), "Native rating changed"
                c["native"]+=1
                continue
            if not er.valid_rating(new.get("rating")):
                assert old.get("rating")==new.get("rating") and old.get("ratingSource")==new.get("ratingSource"), "Unrated fields changed"
                continue
            p=er.pair(old)
            rows=by_pair.get(p,[])
            assert p and pairs[p]==1 and len(rows)==1, "Ambiguous rating"
            row=rows[0]
            assert old.get("available") is not False
            date=dt.date.fromisoformat(str(old.get("released") or old.get("airDate"))[:10])
            assert date<=today and (row["year"] is None or row["year"]==date.year)
            assert row["votes"]>=20 and float(new["rating"])==float(row["rating"])
            assert new.get("ratingSource")=="imdb"
            explicit=er.episode_ids(old)
            if explicit:
                assert explicit=={row["episode_id"]}
            else:
                assert old.get("id")==f"{sid}:{p[0]}:{p[1]}"
                key=er.title_key(old.get("title") or old.get("name"))
                known={er.title_key(row["title"]),er.title_key(row["original_title"])}
                alias=er.LOCALIZED_TITLE_ALIASES.get((sid,*p,row["episode_id"],row["year"]))
                assert key and row["year"]==date.year and (key in known or (alias and key==er.title_key(alias[0]) and er.title_key(alias[1]) in known)), "Unverified anime title"
            c["added"]+=1
        if sid==OVER:
            rated={er.pair(v) for v in meta.get("videos",[]) if er.valid_rating(v.get("rating"))}
            assert {(1,i) for i in range(1,12)}<=rated, "Overgeared missing aired slot"
            for v in meta.get("videos",[]):
                if er.pair(v)==(1,12):
                    date=dt.date.fromisoformat(str(v.get("released") or v.get("airDate"))[:10])
                    if date>today:
                        assert not er.valid_rating(v.get("rating")), "Future episode rated"
            totals["overgeared_pass"]=1
        elif c["added"]:
            totals["other_anime_enriched"]+=1
        totals["verified_series"]+=1
        totals["added"]+=c["added"]
        totals["native"]+=c["native"]
        print(sid,meta.get("name"),dict(c),"non-rating parity PASS")
print("SUMMARY",json.dumps(dict(totals),sort_keys=True))
assert totals["overgeared_pass"]==1
if expected_version=="1.1.0-beta.2a":
    assert totals["verified_series"]==7 and totals["added"]==183 and not totals["unavailable"] and not totals["unverified_sample"], "Beta 2 anime baseline changed; review before promotion"
if totals["other_anime_enriched"]<2:
    raise SystemExit("INCONCLUSIVE: fewer than two other anime with newly enriched ratings; broaden verified sample before stable promotion")
print("PASS: anime sample identity, score and non-rating parity")
