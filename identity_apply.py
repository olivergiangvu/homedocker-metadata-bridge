"""Beta 3A: restricted reviewed-rating application kernel.

Not a runtime hook. A caller must establish real evidence, authorize exact
private packet bytes and supply a consistent complete local parent snapshot.
No provider I/O, filesystem writes, automatic approvals, or score persistence.
"""
import datetime as dt
import hashlib
import json
import re
from collections import Counter, defaultdict

import episode_ratings as er
import identity_review as review
import identity_shadow as sh

MAX_PACKET=256*1024
MAX_RECORDS=512
MAX_SERIES=32
MAX_ROWS=4000
POLICY="beta3a-reviewed-v1"
HEX=re.compile(r"[0-9a-f]{64}")
FIELDS={"video_id","sh_slot","sh_title","sh_released","episode_id","parent_id",
        "imdb_slot","imdb_title","imdb_original_title","imdb_year"}

def imdb(x):
    return isinstance(x,str) and len(x)<=18 and er.IMDB_ID.fullmatch(x) is not None

def strict_day(value):
    if not isinstance(value,str) or len(value)>64:
        return None
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}",value):
            return dt.date.fromisoformat(value)
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})",value):
            return None
        stamp=dt.datetime.fromisoformat(value.replace("Z","+00:00"))
        return stamp.astimezone(dt.timezone.utc).date()
    except (ValueError,OverflowError):
        return None

def unique_json(pairs):
    out={}
    for k,v in pairs:
        if k in out:
            raise ValueError("duplicate JSON member")
        out[k]=v
    return out

def bounded_text(x,n=1024):
    return isinstance(x,str) and 0<len(x)<=n and bool(x.strip()) and not any(ord(c)<32 for c in x)

def valid_slot(x):
    return isinstance(x,list) and len(x)==2 and all(type(n) is int and 0<n<10**8 for n in x)

def parse_packet(raw,expected_sha,source_revision):
    """Explicit digest pin is authorization, not proof of evidence validity."""
    if (not isinstance(raw,bytes) or not 0<len(raw)<=MAX_PACKET
        or not isinstance(expected_sha,str) or not HEX.fullmatch(expected_sha)
        or hashlib.sha256(raw).hexdigest()!=expected_sha
        or not isinstance(source_revision,str) or not HEX.fullmatch(source_revision)):
        raise ValueError("packet authorization")
    p=json.loads(raw,object_pairs_hook=unique_json)
    if (not isinstance(p,dict) or set(p)!={"schema","policy","source_revision","groups"}
        or type(p["schema"]) is not int or p["schema"]!=2 or p["policy"]!=POLICY
        or p["source_revision"]!=source_revision or not isinstance(p["groups"],dict)
        or not 0<len(p["groups"])<=MAX_SERIES):
        raise ValueError("packet scope")
    groups={}
    seen_vid,seen_eid=set(),set()
    for sid,records in p["groups"].items():
        if not imdb(sid) or not isinstance(records,list) or not records:
            raise ValueError("parent scope")
        clean=[]
        for r in records:
            if (not isinstance(r,dict) or set(r)!={"identity","decision","reviewer","evidence_ref"}
                or r["decision"]!="approved" or not bounded_text(r["reviewer"],128)
                or not bounded_text(r["evidence_ref"],2048)):
                raise ValueError("explicit approval required")
            f=r["identity"]
            if (not isinstance(f,dict) or set(f)!=FIELDS or f["parent_id"]!=sid
                or not valid_slot(f["sh_slot"]) or not valid_slot(f["imdb_slot"])
                or f["video_id"]!=f"{sid}:{f['sh_slot'][0]}:{f['sh_slot'][1]}"
                or not imdb(f["episode_id"]) or f["episode_id"]==sid
                or type(f["imdb_year"]) is not int or not 1800<=f["imdb_year"]<=2200
                or not strict_day(f["sh_released"])
                or not bounded_text(f["sh_title"])
                or not all(x is None or bounded_text(x) for x in (f["imdb_title"],f["imdb_original_title"]))):
                raise ValueError("invalid review fingerprint")
            if f["video_id"] in seen_vid or f["episode_id"] in seen_eid:
                raise ValueError("duplicate approved claim")
            seen_vid.add(f["video_id"])
            seen_eid.add(f["episode_id"])
            if len(seen_vid)>MAX_RECORDS:
                raise ValueError("record bound")
            clean.append(r)
        groups[sid]=clean
    if set(groups)&seen_eid:
        raise ValueError("series used as episode")
    return groups

def reserve_existing(meta,sid,rows):
    """Require a uniquely grounded local identity for every existing rating.

    Unknown/ambiguous native or legacy claims block new enrichment for this
    series. Existing rating values are never used to infer identity.
    """
    by_id,by_title,by_slot=defaultdict(list),defaultdict(set),defaultdict(list)
    for r in rows:
        eid=r["episode_id"]
        by_id[eid].append(r)
        by_slot[er.pair(r)].append(r)
        for t in (r.get("title"),r.get("original_title")):
            k=sh.key(t)
            if k:
                by_title[k].add(eid)
    used=set()
    for v in meta["videos"]:
        if not er.valid_rating(v.get("rating")):
            continue
        ids=sh.explicit_ids(v)
        p=er.pair(v)
        d=strict_day(v.get("released") or v.get("airDate"))
        if not p or not d or v.get("id")!=f"{sid}:{p[0]}:{p[1]}":
            raise ValueError("unbound existing rating")
        names=by_title.get(sh.key(v.get("title") or v.get("name")),set())
        # Exact explicit ID or unique named identity only. No offset, date-only,
        # score equality or generic-slot-only identity inference.
        choices=ids or names
        if len(choices)!=1 or (ids and names and ids!=names):
            raise ValueError("unbound existing rating")
        eid=next(iter(choices))
        rr=by_id.get(eid,[])
        if (len(rr)!=1 or rr[0].get("year")!=d.year
            or not er.pair(rr[0]) or len(by_slot[er.pair(rr[0])])!=1 or eid in used):
            raise ValueError("ambiguous existing rating")
        used.add(eid)
    return used

def apply(meta,sid,rows,raw,*,enabled=False,expected_sha=None,
          source_revision=None,today=None,min_votes=20):
    """Return original or a new metadata object with only approved rating edits.

    Must run on a detached, consistent snapshot outside request thread until
    runtime integration qualifies. Never mutate or publish partial failure.
    """
    if enabled is not True:
        return meta,Counter(disabled=1)
    try:
        groups=parse_packet(raw,expected_sha,source_revision)
        if sid not in groups:
            return meta,Counter(no_approved_series=1)
        if (type(today) is not dt.date or type(min_votes) is not int or min_votes<20
            or not isinstance(meta,dict) or meta.get("id")!=sid or sh.explicit_ids(meta)!={sid}
            or not isinstance(meta.get("videos"),list) or len(meta["videos"])>MAX_ROWS
            or any(not isinstance(v,dict) for v in meta["videos"])
            or not isinstance(rows,list) or len(rows)>MAX_ROWS
            or any(not isinstance(r,dict) or r.get("parent_id")!=sid or not imdb(r.get("episode_id"))
                   or r["episode_id"]==sid for r in rows)):
            return meta,Counter(invalid_snapshot=1)
        reserved=reserve_existing(meta,sid,rows)
        reviews=groups[sid]
        # Existing exact reviewed episodes are preserved, not counted as new.
        by_vid=defaultdict(list)
        for v in meta["videos"]:
            if isinstance(v.get("id"),str):
                by_vid[v["id"]].append(v)
        for rec in reviews:
            f=rec["identity"]
            vv=by_vid.get(f["video_id"],[])
            if len(vv)==1 and not er.valid_rating(vv[0].get("rating")) and f["episode_id"] in reserved:
                return meta,Counter(existing_identity_conflict=1)
            d=strict_day(f["sh_released"])
            if not d or d>=today or d!=sh.release_day({"released":f["sh_released"]}):
                return meta,Counter(unverified_airing=1)
        out,stats=review.simulate(meta,sid,rows,reviews,today=today,min_votes=min_votes)
        # Alpha 2's prefix-date parser is stricter here: the packet was bound
        # to an exact timestamp, parsed and checked against the UTC date above.
        if any(stats[k] for k in ("invalid_input","row_parent_conflict","invalid_review_record",
                                  "duplicate_review_claim","stale_or_ambiguous_review",
                                  "explicit_id_conflict","unverified_airing","validator_rejected",
                                  "not_reviewed")):
            return meta,Counter(review_rejected=1)
        if not stats["simulated_added"]:
            return meta,Counter(existing_preserved=stats["existing_rating_preserved"])
        return out,Counter(added=stats["simulated_added"],
                           existing_preserved=stats["existing_rating_preserved"])
    except (ValueError,TypeError,KeyError,OverflowError,RecursionError,AttributeError):
        return meta,Counter(rejected=1)
