"""Alpha 3A: pure Trakt-shaped evidence adapter, no HTTP or runtime imports.

Inputs are caller-supplied, bounded show and season payloads. The caller
must establish their provenance, permitted use and season completeness.
Output is review-only; never manufacture approval or change metadata.
"""
import copy
import datetime as dt
from collections import Counter, defaultdict

import episode_ratings as er
import identity_shadow as sh

MAX_SEASONS = 64
MAX_ROWS = sh.MAX_ROWS

def day(value):
    if not isinstance(value,str) or len(value)>64:
        return None
    try:
        stamp=dt.datetime.fromisoformat(value.replace("Z","+00:00"))
        if stamp.tzinfo is None:
            return None
        return stamp.astimezone(dt.timezone.utc).date()
    except (ValueError,OverflowError):
        return None

def positive_int(x):
    return type(x) is int and x>0

def ids(obj):
    x=obj.get("ids")
    return x if isinstance(x,dict) else {}

def correlate(meta,sid,rows,show,seasons,*,today,min_votes=20):
    """Candidate evidence only, using exact named title + UTC airing day.

    seasons is {provider_season_number: list_of_episode_objects}.
    Provider seasons need NOT agree with canonical or IMDb numbering.
    Uniqueness is limited to supplied scope; partial payloads never prove
    global uniqueness. All rows, including unrated/ambiguous local siblings,
    must be supplied to the existing local validator.
    """
    stats=Counter()
    if (not isinstance(sid,str) or not er.IMDB_ID.fullmatch(sid)
        or not isinstance(meta,dict) or meta.get("id")!=sid
        or sh.explicit_ids(meta)!={sid}
        or not isinstance(show,dict) or ids(show).get("imdb")!=sid
        or not positive_int(ids(show).get("trakt"))):
        return [],Counter(parent_conflict=1)
    videos=meta.get("videos")
    if (not isinstance(videos,list) or not isinstance(rows,list)
        or not isinstance(seasons,dict) or not seasons
        or len(seasons)>MAX_SEASONS or len(videos)>MAX_ROWS or len(rows)>MAX_ROWS
        or type(min_votes) is not int or min_votes<20
        or any(not isinstance(v,dict) for v in videos)
        or any(not isinstance(r,dict) for r in rows)):
        return [],Counter(invalid_input=1)
    if any(r.get("parent_id")!=sid for r in rows):
        return [],Counter(local_parent_conflict=1)
    if any(type(s) is not int or s<0 or not isinstance(v,list) for s,v in seasons.items()):
        return [],Counter(invalid_provider_layout=1)
    if sum(map(len,seasons.values()))>MAX_ROWS:
        return [],Counter(oversized_provider=1)

    provider=[]
    for season,episodes in seasons.items():
        for ep in episodes:
            if (not isinstance(ep,dict) or type(ep.get("season")) is not int
                or ep["season"]!=season or not positive_int(ep.get("number"))):
                return [],Counter(invalid_provider_layout=1)
            provider.append(ep)
    ep_ids=Counter(ids(ep).get("imdb") for ep in provider
                   if isinstance(ids(ep).get("imdb"),str))
    trakt_ids=Counter(ids(ep).get("trakt") for ep in provider
                      if positive_int(ids(ep).get("trakt")))
    provider_slots=Counter((ep["season"],ep["number"]) for ep in provider)
    by_key=defaultdict(list)
    sh_keys=defaultdict(list)
    for ep in provider:
        k=(sh.key(ep.get("title")),day(ep.get("first_aired")))
        if all(k):
            by_key[k].append(ep)
    for i,v in enumerate(videos):
        k=(sh.key(v.get("title") or v.get("name")),day(v.get("released") or v.get("airDate")))
        if all(k):
            sh_keys[k].append(i)

    # Use a copy for the local validator. Matching already-rated episodes
    # also reserves their provider identity against competing new claims.
    proposed=copy.deepcopy(meta)
    eligible={}
    for k,indices in sh_keys.items():
        matches=by_key.get(k,[])
        if len(indices)!=1 or len(matches)!=1:
            stats["no_unique_title_day"]+=len(indices)
            continue
        i=indices[0]
        v=videos[i]
        ep=matches[0]
        eid=ids(ep).get("imdb")
        tid=ids(ep).get("trakt")
        slot=(ep["season"],ep["number"])
        if (not isinstance(eid,str) or not er.IMDB_ID.fullmatch(eid)
            or eid==sid or ep_ids[eid]!=1 or not positive_int(tid)
            or trakt_ids[tid]!=1 or provider_slots[slot]!=1):
            stats["ambiguous_provider_identity"]+=1
            continue
        explicit=sh.explicit_ids(v)
        if explicit and explicit!={eid}:
            # Do not let a known competing claim qualify another episode.
            return [],Counter(explicit_identity_conflict=1)
        proposed["videos"][i]["_imdbId"]=eid
        pair=er.pair(v)
        if (not pair or v.get("id")!=f"{sid}:{pair[0]}:{pair[1]}"
            or slot[0]==0 or k[1]>=today
            or v.get("available") is False or er.valid_rating(v.get("rating"))):
            stats["not_new_regular_aired"]+=1
            continue
        eligible[v.get("id")]=(eid,tid,slot,k[1])
    proposals,local=sh.propose(proposed,sid,rows,today=today,min_votes=min_votes)
    out=[]
    for p in proposals:
        item=eligible.get(p["video_id"])
        if not item or p["evidence"]!="explicit_id" or item[0]!=p["episode_id"]:
            continue
        eid,tid,slot,date=item
        out.append(dict(p,evidence="trakt_title_day_id_review",
                        provider_slot=slot,provider_episode_id=tid,
                        aired_day=date.isoformat(),decision="pending"))
    stats["provider_rows"]=len(provider)
    stats["review_candidates"]=len(out)
    stats["local_gate_rejected"]=len(eligible)-len(out)
    return out,stats
