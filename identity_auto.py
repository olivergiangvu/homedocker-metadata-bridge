"""Beta 3B.1: detached classification of local identity evidence.

No approvals, ratings, provider calls or production hooks. The caller must
supply genuine canonical source metadata, not a copy with inferred IDs
injected, and the complete bounded local parent query. This module cannot
establish source provenance itself. External corroboration is not enabled.
"""
import datetime as dt
from collections import Counter, defaultdict

import episode_ratings as er
import identity_apply as ia
import identity_shadow as sh

MAX_ROWS=ia.MAX_ROWS
POLICY="beta3b-explicit-v1"

def explicit_fields_valid(v):
    nested=v.get("ids")
    if nested is not None and not isinstance(nested,dict):
        return False
    vals=[v.get(k) for k in ("_imdbId","imdb_id","imdbId")]
    if isinstance(nested,dict):
        vals.append(nested.get("imdb"))
    # Empty optional fields are absence; malformed nonempty claims are not.
    return all(x is None or x=="" or ia.imdb(x) for x in vals)

def strict_release(v,today):
    values=[v[k] for k in ("released","airDate") if v.get(k) not in (None,"")]
    if not values:
        return None
    days=[ia.strict_day(x) for x in values]
    if (not days[0] or any(d!=days[0] for d in days)
        or days[0]>=today or days[0]!=sh.release_day(v)
        or v.get("available") is False):
        return None
    return days[0]

def classify(meta,sid,rows,*,today,min_votes=20):
    """Return candidates and counters; qualified means structural checks only.

    Explicit-ID classification is contingent on caller-established provenance.
    Title/year matches remain pending even when cross-slot and unique. Never
    infer provenance from provider name, a synthetic ID or rating equality.
    """
    stats=Counter()
    try:
        if (not ia.imdb(sid) or type(today) is not dt.date
            or type(min_votes) is not int or min_votes<20
            or not isinstance(meta,dict) or meta.get("id")!=sid
            or not explicit_fields_valid(meta) or sh.explicit_ids(meta)!={sid}
            or not isinstance(meta.get("videos"),list) or len(meta["videos"])>MAX_ROWS
            or not isinstance(rows,list) or len(rows)>MAX_ROWS
            or any(not isinstance(v,dict) for v in meta["videos"])
            or any(not isinstance(r,dict) or r.get("parent_id")!=sid
                   or not ia.imdb(r.get("episode_id")) or r["episode_id"]==sid for r in rows)):
            return [],Counter(invalid_snapshot=1)
        videos=meta["videos"]
        by_vid=defaultdict(list)
        by_id=defaultdict(list)
        by_slot=defaultdict(list)
        for v in videos:
            if isinstance(v.get("id"),str):
                by_vid[v["id"]].append(v)
        for r in rows:
            by_id[r["episode_id"]].append(r)
            by_slot[er.pair(r)].append(r)
        proposals,base=sh.propose(meta,sid,rows,today=today,min_votes=min_votes)
        stats.update({"shadow_"+k:n for k,n in base.items()})
        # A malformed explicit claim anywhere in this series can conceal a
        # competing claimant. Do not qualify any automatic evidence in that case.
        claims_clean=all(explicit_fields_valid(v) for v in videos)
        # The automatic lane requires stronger reservation than the reviewed
        # lane: every already-rated episode must have an original explicit ID.
        # Unknown legacy/native ownership blocks automatic qualification only.
        reserved=set()
        existing_bound=claims_clean
        for v in videos:
            if not er.valid_rating(v.get("rating")):
                continue
            ids=sh.explicit_ids(v)
            if len(ids)!=1 or not strict_release(v,today):
                existing_bound=False
                continue
            eid=next(iter(ids))
            if eid in reserved:
                existing_bound=False
            reserved.add(eid)
        if existing_bound:
            try:
                existing_bound=ia.reserve_existing(meta,sid,rows)==reserved
            except (ValueError,TypeError,KeyError):
                existing_bound=False
        if not existing_bound:
            stats["automatic_series_blocked"]=1
        result=[]
        for p in proposals:
            vv=by_vid[p["video_id"]]
            rr=by_id[p["episode_id"]]
            if len(vv)!=1 or len(rr)!=1:
                stats["duplicate_identity"]=1+stats["duplicate_identity"]
                continue
            v,row=vv[0],rr[0]
            day=strict_release(v,today)
            if not day or type(row.get("year")) is not int or row["year"]!=day.year:
                stats["strict_airing_or_year_rejected"]+=1
                continue
            if not explicit_fields_valid(v) or not sh.qualified(row,min_votes):
                stats["invalid_claim_or_score"]+=1
                continue
            if p["evidence"]=="explicit_id":
                if (existing_bound and p["episode_id"] not in reserved
                    and sh.explicit_ids(v)=={p["episode_id"]}
                    and er.pair(row) is not None and len(by_slot[er.pair(row)])==1):
                    tier="explicit_id_qualified"
                else:
                    tier="explicit_id_pending"
            else:
                tier="title_year_pending"
            result.append(dict(p,classification=tier))
            stats[tier]+=1
        # Output is deliberately not an approval packet, and contains no score.
        return result,stats
    except (ValueError,TypeError,KeyError,OverflowError,RecursionError,AttributeError):
        return [],Counter(invalid_snapshot=1)
