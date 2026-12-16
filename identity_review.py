"""Alpha 2 prototype: simulate only explicitly reviewed identities.

No external requests, persistence, or runtime import. Review records are
operator assertions, not cryptographic proof of independent source provenance.
Never treat a generated proposal as a reviewed record automatically.
"""
import copy
import datetime as dt
from collections import Counter, defaultdict

import episode_ratings as er
import identity_shadow as sh

MAX_REVIEWS = 2000

def fingerprint(v, row):
    """Bind review to exact current identity facts, not the mutable score."""
    return {
        "video_id": v.get("id"),
        "sh_slot": list(er.pair(v) or ()),
        "sh_title": v.get("title") or v.get("name"),
        "sh_released": v.get("released") or v.get("airDate"),
        "episode_id": row.get("episode_id"),
        "parent_id": row.get("parent_id"),
        "imdb_slot": list(er.pair(row) or ()),
        "imdb_title": row.get("title"),
        "imdb_original_title": row.get("original_title"),
        "imdb_year": row.get("year"),
    }

def simulate(meta, sid, rows, reviews, *, today, min_votes=20):
    """Return a NEW metadata object; use the same conservative validator.

    Each record needs exact fingerprint, decision='approved', nonempty
    reviewer and evidence_ref. The caller must independently establish that
    evidence really supports identity and that its use is permitted.
    """
    out = copy.deepcopy(meta)
    stats = Counter()
    if (not isinstance(meta, dict) or not isinstance(sid,str)
            or not er.IMDB_ID.fullmatch(sid) or meta.get("id") != sid
            or sh.explicit_ids(meta) != {sid}
            or not isinstance(rows,list) or len(rows)>sh.MAX_ROWS
            or not isinstance(meta.get("videos"),list)
            or len(meta["videos"])>sh.MAX_ROWS
            or not isinstance(reviews,list) or len(reviews)>MAX_REVIEWS
            or type(min_votes) is not int or min_votes<20):
        return out, Counter(invalid_input=1)
    by_video, by_episode = defaultdict(list), defaultdict(list)
    for v in meta["videos"]:
        if isinstance(v,dict) and isinstance(v.get("id"),str):
            by_video[v["id"]].append(v)
    for row in rows:
        if not isinstance(row,dict) or row.get("parent_id")!=sid or not isinstance(row.get("episode_id"),str):
            return out, Counter(row_parent_conflict=1)
        by_episode[row["episode_id"]].append(row)
    # Reserve every reviewed claim, even conflicting or rejected records.
    video_claims, episode_claims = Counter(), Counter()
    for review in reviews:
        if not isinstance(review,dict) or not isinstance(review.get("identity"),dict):
            return out, Counter(invalid_review_record=1)
        f=review["identity"]
        vid,eid=f.get("video_id"),f.get("episode_id")
        if not isinstance(vid,str) or not isinstance(eid,str):
            return out, Counter(invalid_review_record=1)
        video_claims[vid]+=1
        episode_claims[eid]+=1
    approved={}
    for review in reviews:
        f=review["identity"]
        vid,eid=f["video_id"],f["episode_id"]
        if review.get("decision")!="approved" or any(
            not isinstance(review.get(k),str) or not review[k].strip() or len(review[k])>2048
            for k in ("reviewer","evidence_ref")):
            stats["not_reviewed"]+=1
            continue
        if video_claims[vid]!=1 or episode_claims[eid]!=1:
            stats["duplicate_review_claim"]+=1
            continue
        vv,rr=by_video[vid],by_episode[eid]
        if len(vv)!=1 or len(rr)!=1 or fingerprint(vv[0],rr[0])!=f:
            stats["stale_or_ambiguous_review"]+=1
            continue
        v,row=vv[0],rr[0]
        ids=sh.explicit_ids(v)
        if (ids and ids!={eid}) or not er.IMDB_ID.fullmatch(eid) or eid==sid:
            stats["explicit_id_conflict"]+=1
            continue
        if er.valid_rating(v.get("rating")):
            stats["existing_rating_preserved"]+=1
            continue
        # ISO date-only metadata is accepted only for a past UTC day.
        # Same-day and future entries require a later audit.
        day=sh.release_day(v)
        if not day or day>=today or v.get("available") is False:
            stats["unverified_airing"]+=1
            continue
        approved[vid]=eid
    proposed_input=copy.deepcopy(meta)
    for v in proposed_input["videos"]:
        if isinstance(v,dict) and isinstance(v.get("id"),str) and v["id"] in approved:
            v["_imdbId"]=approved[v["id"]]
    proposals, diagnostics=sh.propose(proposed_input,sid,rows,today=today,min_votes=min_votes)
    validated={p["video_id"]:p["episode_id"] for p in proposals
               if p["evidence"]=="explicit_id" and approved.get(p["video_id"])==p["episode_id"]}
    stats["validator_rejected"]=len(approved)-len(validated)
    for v in out["videos"]:
        if isinstance(v,dict) and isinstance(v.get("id"),str) and v["id"] in validated:
            row=by_episode[validated[v["id"]]][0]
            v["rating"]=float(row["rating"])
            v["ratingSource"]="imdb"
            stats["simulated_added"]+=1
    return out, stats
