"""Beta 3A.2 detached live qualification, never a production approval tool.

Only the existing Alpha 2 simulation packet is accepted. Schema-2 fixtures
are ephemeral and explicitly test-only. No writes, no rating publication,
no new external identity requests, no Docker recreation.
"""
import argparse
import copy
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import resource
import statistics
import subprocess
import time
import urllib.request
from collections import Counter
from contextlib import closing

BASELINE="d5725082abea7379e5f3a51553f21e7f951af478"
REVIEW_ENGINE="6c253734d880b8d2d9e043f2dece5a9d382019d1"
REF="dcde55bfb51a1761558910749da78edb5f58a25f"
RAW="https://raw.githubusercontent.com/olivergiangvu/homedocker-metadata-bridge/"
MODULES={
    "identity_shadow":"7e8b71a58ae3d850f7b509bbf24f454370b14331",
    "identity_review":"8cc532364b236cb1cf37324d8735670af6ea6838",
    "identity_apply":"3c935b8b41e9f2d83380eb1f2ea205f78d9399c2",
}
SAMPLES={"tt0388629":"One Piece","tt9335498":"Demon Slayer",
         "tt0988824":"Naruto Shippuden","tt22248376":"Frieren"}
CONTAINER="homedocker-metadata-bridge"
IDENTITIES_SHA="9c720a490a9e4ed901f0cc59df0b7829a26eb95c338e6115118ccee9c3d38501"

def read_bounded(path,cap):
    with path.open("rb") as f:
        b=f.read(cap+1)
    if len(b)>cap:
        raise ValueError("input bound")
    return b

def load_packet(raw):
    p=json.loads(raw)
    if (not isinstance(p,dict) or p.get("schema")!=1
        or p.get("baseline")!=BASELINE or p.get("review_engine")!=REVIEW_ENGINE
        or not isinstance(p.get("groups"),dict) or set(p["groups"])!=set(SAMPLES)):
        raise ValueError("expected original Alpha 2 qualified packet")
    count=Counter()
    clean={}
    for sid,records in p["groups"].items():
        if not isinstance(records,list) or len(records)!=3:
            raise ValueError("expected three records per series")
        clean[sid]=[]
        for rec in records:
            if (not isinstance(rec,dict) or not isinstance(rec.get("identity"),dict)
                or rec["identity"].get("parent_id")!=sid
                or rec.get("decision") not in ("approved","pending")):
                raise ValueError("unexpected sample record")
            expected_decision="pending" if rec["identity"].get("episode_id")=="tt46512236" else "approved"
            if rec["decision"]!=expected_decision:
                raise ValueError("original simulation decision changed")
            count[rec["decision"]]+=1
            # Evidence text and reviewer identity are not sent into the container.
            # This is a simulation fixture, not an approval for deployment.
            clean[sid].append({"identity":rec["identity"],"decision":rec["decision"],
                "reviewer":"TEST FIXTURE ONLY" if rec["decision"]=="approved" else "",
                "evidence_ref":"Prior Alpha 2 simulation; not independent proof or production authorization"
                    if rec["decision"]=="approved" else ""})
    if count!=Counter(approved=11,pending=1):
        raise ValueError("expected 11 simulation approvals and one pending")
    identities={sid:[r["identity"] for r in records] for sid,records in clean.items()}
    if hashlib.sha256(json.dumps(identities,sort_keys=True,ensure_ascii=True,
            separators=(",",":")).encode()).hexdigest()!=IDENTITIES_SHA:
        raise ValueError("original simulation identity fixture changed")
    return clean

def get(path,base="http://127.0.0.1:18123",cap=8*1024*1024):
    with urllib.request.urlopen(base+path,timeout=20) as resp:
        data=resp.read(cap+1)
    if len(data)>cap:
        raise ValueError("local response bound")
    return json.loads(data)

def file_token(path):
    try:
        s=os.stat(path)
        return (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns)
    except FileNotFoundError:
        return None

def fixture_bytes(groups,source,policy):
    return json.dumps({"schema":2,"policy":policy,"source_revision":source,
        "groups":{sid:[r for r in records if r["decision"]=="approved"]
                  for sid,records in groups.items()}},ensure_ascii=True,
        sort_keys=True,separators=(",",":")).encode()

def check_changes(meta,out,rows,records,expected):
    """Independent full-object check: only exact two-field edits permitted."""
    import episode_ratings as er
    by_id={}
    for row in rows:
        by_id.setdefault(row["episode_id"],[]).append(row)
    approved={r["identity"]["video_id"]:r["identity"]["episode_id"]
              for r in records if r["decision"]=="approved"}
    if len(meta["videos"])!=len(out["videos"]):
        raise AssertionError("episode count changed")
    want=copy.deepcopy(meta)
    count=0
    for i,(old,new) in enumerate(zip(meta["videos"],out["videos"])):
        if old==new:
            continue
        if er.valid_rating(old.get("rating")) or old.get("id") not in approved:
            raise AssertionError("existing or unapproved video changed")
        rr=by_id[approved[old["id"]]]
        if (len(rr)!=1 or type(rr[0]["votes"]) is not int or rr[0]["votes"]<20
            or not er.valid_rating(rr[0]["rating"])):
            raise AssertionError("invalid score")
        want["videos"][i]["rating"]=float(rr[0]["rating"])
        want["videos"][i]["ratingSource"]="imdb"
        count+=1
    if want!=out or count!=expected:
        raise AssertionError("response parity or count")
    return count

def container_main(groups):
    import bridge
    import episode_ratings as er
    import identity_review as ir
    import identity_apply as ia
    path=bridge.EPISODE_RATINGS_PATH
    def state():
        a=file_token(path)
        source=get("/ui/api/sources","http://127.0.0.1:18124",256*1024)
        status=get("/ratings/status",cap=65536)
        b=file_token(path)
        rev=source.get("active_revision")
        if (not a or a!=b or source.get("pending_restart") or source.get("applying")
            or source.get("activation_error") or rev!=source.get("revision")
            or not isinstance(rev,str) or not ia.HEX.fullmatch(rev)
            or status.get("status")!="ready" or not status.get("enabled")
            or status.get("min_votes")!=20):
            raise RuntimeError("unsettled snapshot")
        return (rev,status["built_at"],b,file_token(bridge.OVERRIDES_FILE),
                dt.datetime.now(dt.timezone.utc).date())
    if get("/health")["version"]!="1.0.3":
        raise SystemExit("expected v1.0.3")
    initial=state()
    raw=fixture_bytes(groups,initial[0],ia.POLICY)
    sha=hashlib.sha256(raw).hexdigest()
    ia.parse_packet(raw,sha,initial[0])
    total=Counter()
    for sid,label in SAMPLES.items():
        meta=get("/meta/series/"+sid+".json")["meta"]
        if bridge.ids_of(meta).get("imdb")!=sid or meta.get("id")!=sid:
            raise RuntimeError("parent mismatch")
        t=time.perf_counter()
        with closing(er.connect(path)) as db:
            built=db.execute("SELECT value FROM index_info WHERE key='built_at'").fetchone()
            rows=[dict(r) for r in db.execute(
                "SELECT parent_id,episode_id,season,episode,title,original_title,year,rating,votes "
                "FROM episodes WHERE parent_id=? LIMIT ?",(sid,ia.MAX_ROWS+1))]
        db_ms=(time.perf_counter()-t)*1000
        if not built or built[0]!=initial[1] or state()!=initial or len(rows)>ia.MAX_ROWS:
            raise RuntimeError("snapshot changed or oversized")
        original=copy.deepcopy(meta)
        records=groups[sid]
        approved=sum(r["decision"]=="approved" for r in records)
        times_a,times_b=[],[]
        opts=dict(enabled=True,expected_sha=sha,source_revision=initial[0],
                  today=initial[4],min_votes=20)
        for i in range(3):
            # Alternate order to reduce systematic timing bias.
            for mode in (("a","b") if i%2==0 else ("b","a")):
                t=time.perf_counter()
                if mode=="a":
                    old,sa=ir.simulate(meta,sid,rows,records,today=initial[4],min_votes=20)
                    times_a.append((time.perf_counter()-t)*1000)
                else:
                    new,sb=ia.apply(meta,sid,rows,raw,**opts)
                    times_b.append((time.perf_counter()-t)*1000)
        if meta!=original:
            raise AssertionError("input mutation")
        n_old=check_changes(original,old,rows,records,sa["simulated_added"])
        n_new=check_changes(original,new,rows,records,sb["added"])
        if n_new>n_old:
            raise AssertionError("stricter validator expanded coverage")
        # If both engines apply a mapping it must have the same exact score.
        for a,b,c in zip(original["videos"],old["videos"],new["videos"]):
            if c!=a and c!=b:
                raise AssertionError("engine score disagreement")
        tests=0
        for overrides in ({"enabled":False},{"expected_sha":"0"*64},
                          {"source_revision":"0"*64}):
            result,_=ia.apply(meta,sid,rows,raw,**dict(opts,**overrides))
            if result!=original:
                raise AssertionError("negative gate changed response")
            tests+=1
        reason="accepted"
        if n_new<approved:
            try:
                ia.reserve_existing(meta,sid,rows)
                reason="review_or_eligibility_gate"
            except (ValueError,TypeError,KeyError):
                reason="existing_identity_not_fully_bound"
        if state()!=initial or get("/meta/series/"+sid+".json")["meta"]!=original:
            raise SystemExit("INCONCLUSIVE: live metadata/snapshot changed")
        total.update(approved=approved,alpha2_added=n_old,beta3_added=n_new,
                     negative_checks=tests,series=1)
        print(label,json.dumps({"approved_fixtures":approved,"alpha2_added":n_old,
            "beta3_added":n_new,"blocked":approved-n_new,"reason":reason,
            "beta3_stats":dict(sb),"db_ms":round(db_ms,3),
            "alpha2_median_ms":round(statistics.median(times_a),3),
            "beta3_median_ms":round(statistics.median(times_b),3),
            "non_rating_parity":True,"negative_checks":tests}),flush=True)
    if state()!=initial:
        raise SystemExit("INCONCLUSIVE: state changed")
    print("SUMMARY",json.dumps(dict(total,peak_process_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
          production_mutated=False,production_approvals_created=0),sort_keys=True))
    if total["alpha2_added"]!=11 or not total["beta3_added"]:
        raise SystemExit("INCONCLUSIVE: prior baseline or positive control not reproduced")
    print("BETA3A SAFETY PASS — detached simulation only")
    print("COVERAGE", "FULL" if total["beta3_added"]==11 else "REVIEW — stricter gate blocked some fixtures")

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("packet",type=Path)
    args=p.parse_args()
    groups=load_packet(read_bounded(args.packet,1024*1024))
    active=subprocess.check_output(["sudo","docker","inspect","--format",
        '{{index .Config.Labels "org.opencontainers.image.revision"}}',CONTAINER],text=True).strip()
    if active!=BASELINE:
        raise SystemExit("unexpected active revision")
    pieces=["import sys,types"]
    for name,expected in MODULES.items():
        with urllib.request.urlopen(RAW+REF+"/"+name+".py",timeout=20) as resp:
            data=resp.read(1024*1024+1)
        if len(data)>1024*1024 or hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest()!=expected:
            raise ValueError("module integrity failure: "+name)
        pieces.append(f"m=types.ModuleType({name!r});sys.modules[{name!r}]=m")
        pieces.append(f"exec(compile({data.decode()!r},{name+'.py'!r},'exec'),m.__dict__)")
    source=Path(__file__).read_text()
    pieces.extend(["ns={'__name__':'beta3_diagnostic'}",
        f"exec(compile({source!r},'beta3_audit.py','exec'),ns)",
        f"ns['container_main']({groups!r})"])
    print("TEST FIXTURES ONLY — no production approvals created",flush=True)
    result=subprocess.run(["sudo","docker","exec","-i",CONTAINER,"python3","-B","-"],
        input="\n".join(pieces),text=True,timeout=240,check=False)
    raise SystemExit(result.returncode)

if __name__=="__main__":
    main()
