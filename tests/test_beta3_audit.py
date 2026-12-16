import copy
import hashlib
import importlib.util
import json
import pathlib
import unittest
from unittest.mock import patch

spec=importlib.util.spec_from_file_location("audit_beta3_apply",
    pathlib.Path(__file__).resolve().parents[1]/"scripts/audit_beta3_apply.py")
audit=importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)

def packet():
    groups={}
    for i,sid in enumerate(audit.SAMPLES):
        groups[sid]=[]
        for n in range(1,4):
            eid="tt46512236" if i==0 and n==3 else f"tt{90000+i*10+n}"
            groups[sid].append({"identity":{"parent_id":sid,"episode_id":eid,
                "video_id":f"{sid}:1:{n}"},"decision":"pending" if eid=="tt46512236" else "approved",
                "reviewer":"private name","evidence_ref":"private reference"})
    return {"schema":1,"baseline":audit.BASELINE,"review_engine":audit.REVIEW_ENGINE,"groups":groups}

def fixture_digest(p):
    ids={sid:[r["identity"] for r in records] for sid,records in p["groups"].items()}
    return hashlib.sha256(json.dumps(ids,sort_keys=True,ensure_ascii=True,
        separators=(",",":")).encode()).hexdigest()

class AuditTests(unittest.TestCase):
    def test_ephemeral_fixture_projection(self):
        p=packet()
        with patch.object(audit,"IDENTITIES_SHA",fixture_digest(p)):
            g=audit.load_packet(json.dumps(p).encode())
        raw=audit.fixture_bytes(g,"a"*64,"fixture")
        self.assertNotIn(b"private name",raw)
        self.assertNotIn(b"private reference",raw)
        self.assertIn(b"TEST FIXTURE ONLY",raw)
        self.assertEqual(sum(map(len,json.loads(raw)["groups"].values())),11)
        self.assertNotIn(b"tt46512236",raw)

    def test_changed_fingerprint_or_decision(self):
        p=packet()
        with patch.object(audit,"IDENTITIES_SHA",fixture_digest(p)):
            p["groups"]["tt0388629"][0]["identity"]["video_id"]="changed"
            with self.assertRaises(ValueError):
                audit.load_packet(json.dumps(p).encode())
        p=packet()
        with patch.object(audit,"IDENTITIES_SHA",fixture_digest(p)):
            p["groups"]["tt0388629"][0]["decision"]="pending"
            p["groups"]["tt0388629"][2]["decision"]="approved"
            with self.assertRaises(ValueError):
                audit.load_packet(json.dumps(p).encode())

    def test_exact_two_field_change(self):
        m={"id":"tt1000","videos":[{"id":"tt1000:1:1","title":"Fixture"}]}
        rows=[{"episode_id":"tt2000","rating":8.1,"votes":20}]
        reviews=[{"identity":{"video_id":"tt1000:1:1","episode_id":"tt2000"},"decision":"approved"}]
        out=copy.deepcopy(m)
        out["videos"][0].update(rating=8.1,ratingSource="imdb")
        self.assertEqual(audit.check_changes(m,out,rows,reviews,1),1)
        out["videos"][0]["title"]="changed"
        with self.assertRaises(AssertionError):
            audit.check_changes(m,out,rows,reviews,1)

    def test_existing_and_pending_untouched(self):
        m={"id":"tt1000","videos":[{"id":"tt1000:1:1","rating":7.3}]}
        out=copy.deepcopy(m)
        out["videos"][0]["rating"]=9
        with self.assertRaises(AssertionError):
            audit.check_changes(m,out,[],[],1)
        m["videos"][0].pop("rating")
        with self.assertRaises(AssertionError):
            audit.check_changes(m,out,[],[],1)
