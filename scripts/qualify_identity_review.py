"""Bounded Alpha 2 review workflow. Run on HomeDocker host, not production runtime.

collect: create a private pending review packet; no auto-approval.
review: operator checks independent evidence and records an explicit decision.
simulate: re-read current local metadata/SQLite and apply approved reviews to copies.
No provider API requests, Docker rebuild, database writes or live rating changes.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import urllib.request

BASELINE = "d5725082abea7379e5f3a51553f21e7f951af478"
REF = "6c253734d880b8d2d9e043f2dece5a9d382019d1"
RAW = "https://raw.githubusercontent.com/olivergiangvu/homedocker-metadata-bridge/"
MODULES = {
    "identity_shadow": "7e8b71a58ae3d850f7b509bbf24f454370b14331",
    "identity_review": "8cc532364b236cb1cf37324d8735670af6ea6838",
}
CONTAINER = "homedocker-metadata-bridge"
SAMPLES = {
    "tt0388629": "One Piece",
    "tt9335498": "Demon Slayer",
    "tt0988824": "Naruto Shippuden",
    "tt22248376": "Frieren",
}
# Prior probe selections only. These are not approvals.
FRIEREN = {1: "tt23861604", 14: "tt29627244", 28: "tt30220959"}
MAX_PACKET = 1024 * 1024

def get_json(url, cap):
    with urllib.request.urlopen(url, timeout=30) as response:
        raw = response.read(cap+1)
    if len(raw)>cap:
        raise ValueError("oversized response")
    return json.loads(raw)

def read_packet(path):
    if path.stat().st_size > MAX_PACKET:
        raise ValueError("oversized packet")
    packet=json.loads(path.read_text())
    if (not isinstance(packet,dict) or packet.get("schema")!=1
        or packet.get("baseline")!=BASELINE or packet.get("review_engine")!=REF
        or not isinstance(packet.get("groups"),dict)
        or set(packet["groups"])!=set(SAMPLES)):
        raise ValueError("unexpected packet format or revision")
    for sid, records in packet["groups"].items():
        if not isinstance(records,list) or len(records)!=3:
            raise ValueError("expected three sample records per series")
        for record in records:
            if (not isinstance(record,dict) or not isinstance(record.get("identity"),dict)
                or record["identity"].get("parent_id")!=sid
                or record.get("decision") not in ("pending","approved","rejected")):
                raise ValueError("invalid review record")
    return packet

def write_packet(path,packet,replace=False):
    raw=json.dumps(packet,ensure_ascii=False,indent=2)+"\n"
    if len(raw.encode())>MAX_PACKET:
        raise ValueError("oversized packet")
    if not replace:
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,"w") as f:
            f.write(raw)
    else:
        fd,name=tempfile.mkstemp(prefix=".identity-review-",dir=path.parent)
        try:
            with os.fdopen(fd,"w") as f:
                f.write(raw)
            os.replace(name,path)
        finally:
            if os.path.exists(name):
                os.unlink(name)

def choose(proposals,sid):
    ordered=sorted(proposals,key=lambda p:tuple(p["sh_slot"]))
    if len(ordered)<3:
        raise ValueError("insufficient local candidates "+sid)
    if sid=="tt0388629":
        # Include a candidate nearest the previously observed drift region.
        middle=min(ordered[1:-1],key=lambda p:(abs(p["sh_slot"][0]-16),abs(p["sh_slot"][1]-10)))
    else:
        middle=ordered[len(ordered)//2]
    return [ordered[0],middle,ordered[-1]]

def container_main(mode,packet=None):
    import copy
    from collections import Counter,defaultdict
    from contextlib import closing
    import bridge
    import episode_ratings as er
    import identity_shadow as sh
    import identity_review as ir
    base="http://127.0.0.1:18123"
    def get(path):
        return get_json(base+path,8*1024*1024)
    status=get("/ratings/status")
    if (get("/health").get("version")!="1.0.3" or status.get("status")!="ready"
        or status.get("min_votes")!=20 or not status.get("enabled")):
        raise SystemExit("Expected v1.0.3 and ready 20-vote index")
    today=dt.datetime.now(dt.timezone.utc).date()
    snapshot=status["built_at"]
    groups={}
    results={}
    total=Counter()
    for sid,label in SAMPLES.items():
        meta=get("/meta/series/"+sid+".json")["meta"]
        if bridge.ids_of(meta).get("imdb")!=sid or meta.get("id")!=sid:
            raise SystemExit("Parent not verified: "+label)
        with closing(er.connect(bridge.EPISODE_RATINGS_PATH)) as db:
            rows=[dict(r) for r in db.execute(
                "SELECT parent_id,episode_id,season,episode,title,original_title,year,rating,votes "
                "FROM episodes WHERE parent_id=? LIMIT ?",(sid,sh.MAX_ROWS+1))]
        if len(rows)>sh.MAX_ROWS or len(meta.get("videos",[]))>sh.MAX_ROWS:
            raise SystemExit("Oversized series: "+label)
        vs=defaultdict(list)
        rs=defaultdict(list)
        for v in meta["videos"]:
            if isinstance(v,dict) and isinstance(v.get("id"),str):
                vs[v["id"]].append(v)
        for row in rows:
            rs[row["episode_id"]].append(row)
        before=copy.deepcopy(meta)
        if mode=="collect":
            if sid=="tt22248376":
                picks=[{"video_id":f"{sid}:1:{n}","episode_id":eid}
                       for n,eid in FRIEREN.items()]
            else:
                props,_=sh.propose(meta,sid,rows,today=today)
                picks=choose(props,sid)
            records=[]
            for p in picks:
                vv,rr=vs[p["video_id"]],rs[p["episode_id"]]
                if len(vv)!=1 or len(rr)!=1:
                    raise SystemExit("Sample no longer unique: "+label)
                v,row=vv[0],rr[0]
                if er.valid_rating(v.get("rating")) or not sh.qualified(row,20):
                    raise SystemExit("Sample eligibility changed: "+label)
                records.append({"identity":ir.fingerprint(v,row),"decision":"pending",
                                "reviewer":"","evidence_ref":""})
            groups[sid]=records
            out,stats=ir.simulate(meta,sid,rows,records,today=today)
            if out!=before or stats["simulated_added"]:
                raise SystemExit("FAIL: pending evidence changed metadata")
        else:
            records=packet["groups"][sid]
            out,stats=ir.simulate(meta,sid,rows,records,today=today)
            if meta!=before or len(out["videos"])!=len(before["videos"]):
                raise SystemExit("FAIL: metadata mutation or episode count")
            def strip(m):
                m=copy.deepcopy(m)
                for v in m["videos"]:
                    if isinstance(v,dict):
                        v.pop("rating",None)
                        v.pop("ratingSource",None)
                return m
            if strip(out)!=strip(before):
                raise SystemExit("FAIL: non-rating parity")
            added=0
            approved={r["identity"]["video_id"]:r["identity"]["episode_id"]
                      for r in records if r["decision"]=="approved"}
            for a,b in zip(before["videos"],out["videos"]):
                if a==b:
                    continue
                if (not isinstance(a,dict) or er.valid_rating(a.get("rating"))
                    or a.get("id") not in approved):
                    raise SystemExit("FAIL: unapproved or existing rating changed")
                rr=rs[approved[a["id"]]]
                if (len(rr)!=1 or not sh.qualified(rr[0],20)
                    or b.get("rating")!=float(rr[0]["rating"]) or b.get("ratingSource")!="imdb"):
                    raise SystemExit("FAIL: rating mismatch")
                added+=1
            if added!=stats["simulated_added"]:
                raise SystemExit("FAIL: count mismatch")
            results[label]={"approved":sum(r["decision"]=="approved" for r in records),
                            "simulated_added":added,"non_rating_parity":True,"stats":dict(stats)}
            total["approved"]+=results[label]["approved"]
            total["simulated_added"]+=added
    if get("/ratings/status").get("built_at")!=snapshot:
        raise SystemExit("INCONCLUSIVE: snapshot changed during audit")
    if mode=="collect":
        print(json.dumps({"schema":1,"baseline":BASELINE,"review_engine":REF,
                          "snapshot":snapshot,"groups":groups},ensure_ascii=False))
    else:
        result={"series":results,"total":dict(total),"snapshot":snapshot,
                "packet_snapshot":packet.get("snapshot"),"production_mutated":False,
                "qualification":"NO_APPROVALS" if not total["approved"] else
                    ("SIMULATION_PASS" if total["approved"]==total["simulated_added"] else "INCOMPLETE")}
        print(json.dumps(result,ensure_ascii=False,indent=2))
        if result["qualification"]=="INCOMPLETE":
            raise SystemExit(2)

def run_container(mode,packet=None):
    active=subprocess.check_output(["sudo","docker","inspect","--format",
        '{{index .Config.Labels "org.opencontainers.image.revision"}}',CONTAINER],text=True).strip()
    if active!=BASELINE:
        raise SystemExit("Unexpected production revision: "+active)
    pieces=["import sys, types"]
    for name,expected in MODULES.items():
        with urllib.request.urlopen(RAW+REF+"/"+name+".py",timeout=30) as resp:
            data=resp.read(1024*1024+1)
        if len(data)>1024*1024:
            raise ValueError("oversized module")
        sha=hashlib.sha1(("blob "+str(len(data))+"\0").encode()+data).hexdigest()
        if sha!=expected:
            raise ValueError("module hash mismatch: "+name)
        pieces.append(f"m=types.ModuleType({name!r});sys.modules[{name!r}]=m")
        pieces.append(f"exec(compile({data.decode()!r},{name+'.py'!r},'exec'),m.__dict__)")
    source=Path(__file__).read_text()
    pieces.extend(["ns={'__name__':'qualification_container'}",
                   f"exec(compile({source!r},'qualification.py','exec'),ns)",
                   f"ns['container_main']({mode!r},{packet!r})"])
    return subprocess.run(["sudo","docker","exec","-i",CONTAINER,"python3","-B","-"],
                          input="\n".join(pieces),text=True,stdout=subprocess.PIPE,check=False)

def review_input(prompt):
    # Reject invalid terminal input rather than silently repairing evidence.
    while True:
        try:
            value=input(prompt)
        except UnicodeDecodeError:
            print("Invalid UTF-8 input. Re-enter this line.",file=sys.stderr)
            continue
        except (EOFError,KeyboardInterrupt):
            raise SystemExit("\nReview stopped. Previously saved decisions remain unchanged.")
        if any(0xD800<=ord(c)<=0xDFFF or c=="\ufffd" or ord(c)<32 or ord(c)==127 for c in value):
            print("Invalid terminal characters. Re-enter this line.",file=sys.stderr)
            continue
        return value

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode",choices=("collect","review","simulate"))
    p.add_argument("packet",type=Path)
    p.add_argument("--reviewer",help="Local reviewer name; review mode only")
    args=p.parse_args()
    if args.reviewer is not None and args.mode!="review":
        p.error("--reviewer is only valid in review mode")
    if args.mode=="collect":
        if args.packet.exists():
            raise SystemExit("Packet exists; will not overwrite")
        result=run_container("collect")
        if result.returncode:
            raise SystemExit(result.returncode)
        packet=json.loads(result.stdout)
        write_packet(args.packet,packet)
        print("Collected 12 pending reviews into",args.packet,"(private; no automatic approval)")
        for sid,records in packet["groups"].items():
            print(SAMPLES[sid],len(records))
    elif args.mode=="review":
        packet=read_packet(args.packet)
        reviewer=(args.reviewer if args.reviewer is not None else review_input("Reviewer name (local only): ")).strip()
        if any(0xD800<=ord(c)<=0xDFFF or c=="\ufffd" or ord(c)<32 or ord(c)==127 for c in reviewer):
            raise SystemExit("Invalid reviewer name")
        if not reviewer or len(reviewer)>2048:
            raise SystemExit("Reviewer required")
        for sid,records in packet["groups"].items():
            for rec in records:
                f=rec["identity"]
                print("\n",SAMPLES[sid],json.dumps(f,ensure_ascii=False,indent=2))
                print("IMDb reference: https://www.imdb.com/title/"+f["episode_id"]+"/")
                print("Check parent, actual episode title/translation, air date and conflicting identities.")
                print("Current decision:",rec["decision"])
                answer=review_input("Independently reviewed? [a]pprove / [r]eject / Enter skip: ").strip().lower()
                if answer not in ("a","r"):
                    continue
                evidence=review_input("Actual evidence reference (URL and brief reason; no credentials): ").strip()
                if not evidence or len(evidence)>2048:
                    print("No evidence supplied; unchanged.")
                    continue
                rec.update(decision="approved" if answer=="a" else "rejected",
                           reviewer=reviewer,evidence_ref=evidence)
                write_packet(args.packet,packet,replace=True)
        print("Review decisions saved locally; not uploaded.")
    else:
        packet=read_packet(args.packet)
        result=run_container("simulate",packet)
        print(result.stdout,end="")
        raise SystemExit(result.returncode)

if __name__=="__main__":
    main()
