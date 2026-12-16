import copy
import datetime as dt
import sqlite3
import tempfile
import unittest
from pathlib import Path

import episode_ratings as er
import identity_snapshot as sn

SID="tt1000"
TODAY=dt.date(2026,12,16)

def meta():
    return {"id":SID,"videos":[{"id":SID+":2:1","season":2,"episode":1,
         "title":"New Journey","released":"2024-01-01T12:00:00Z"}]}

def rows():
    return [{"parent_id":SID,"episode_id":"tt2001","season":1,"episode":41,
             "title":"New Journey","original_title":"New Journey","year":2024,
             "rating":8.2,"votes":20}]

class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.m=meta()
        self.s=("a"*64,"build1",(1,2,3,4),TODAY)
        self.r=rows()
        self.loader=sn.LocalSnapshot(lambda:self.s,lambda sid:copy.deepcopy(self.m),
                                    lambda sid:(self.s[1],copy.deepcopy(self.r)))

    def test_stable_local_proposal(self):
        rev=self.loader.revision(SID)
        self.assertEqual(len(rev),64)
        p=self.loader.load(SID,rev)
        self.assertEqual(len(p),1)
        self.assertEqual(p[0]["episode_id"],"tt2001")
        self.assertNotIn("rating",self.m["videos"][0])

    def test_artwork_irrelevant(self):
        rev=self.loader.revision(SID)
        self.m["videos"][0]["thumbnail"]="https://example.invalid/image"
        self.m["description"]="changed"
        self.assertEqual(self.loader.revision(SID),rev)

    def test_identity_fields_invalidate(self):
        for key,value in (("title","Other"),("episode",2),("id",SID+":2:2"),
                          ("released","2024-01-02"),("available",False),
                          ("rating",9.1),("_imdbId","tt2002")):
            self.m=meta()
            old=self.loader.revision(SID)
            self.m["videos"][0][key]=value
            self.assertNotEqual(self.loader.revision(SID),old)
            with self.assertRaises(sn.StaleSnapshot):
                self.loader.load(SID,old)

    def test_all_state_fields_and_policy(self):
        old=self.loader.revision(SID)
        base=self.s
        for i,x in enumerate(("b"*64,"build2",(1,9,3,4),TODAY+dt.timedelta(days=1))):
            self.s=base[:i]+(x,)+base[i+1:]
            self.assertNotEqual(self.loader.revision(SID),old)
            with self.assertRaises(sn.StaleSnapshot):
                self.loader.load(SID,old)
        self.s=base
        other=sn.LocalSnapshot(lambda:self.s,lambda sid:self.m,lambda sid:("build1",self.r),min_votes=21)
        self.assertNotEqual(other.revision(SID),old)

    def test_refresh_during_capture(self):
        def changed(sid):
            self.s=("a"*64,"build2",(1,3,3,4),TODAY)
            return self.m
        self.loader.metadata=changed
        with self.assertRaises(sn.StaleSnapshot):
            self.loader.revision(SID)

    def test_database_connection_mismatch(self):
        rev=self.loader.revision(SID)
        self.loader.read_rows=lambda sid:("different-build",self.r)
        with self.assertRaises(sn.StaleSnapshot):
            self.loader.load(SID,rev)

    def test_refresh_during_read(self):
        rev=self.loader.revision(SID)
        def read(sid):
            self.s=("a"*64,"build2",(1,3,3,4),TODAY)
            return "build1",self.r
        self.loader.read_rows=read
        with self.assertRaises(sn.StaleSnapshot):
            self.loader.load(SID,rev)

    def test_identity_change_during_read(self):
        rev=self.loader.revision(SID)
        def read(sid):
            self.m["videos"][0]["title"]="changed"
            return "build1",self.r
        self.loader.read_rows=read
        with self.assertRaises(sn.StaleSnapshot):
            self.loader.load(SID,rev)

    def test_invalid_parent_and_rows(self):
        rev=self.loader.revision(SID)
        self.loader.read_rows=lambda sid:("build1",[None])
        with self.assertRaises(ValueError):
            self.loader.load(SID,rev)
        self.m["id"]="tt9999"
        with self.assertRaises(ValueError):
            self.loader.revision(SID)

    def test_same_connection_sqlite_read(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"index.sqlite"
            with sqlite3.connect(p) as db:
                db.execute(f"PRAGMA user_version={er.SCHEMA_VERSION}")
                db.execute("CREATE TABLE index_info(key TEXT,value TEXT)")
                db.execute("INSERT INTO index_info VALUES('built_at','build1')")
                db.execute("CREATE TABLE episodes(parent_id TEXT,episode_id TEXT,season INTEGER,episode INTEGER,title TEXT,original_title TEXT,year INTEGER,rating REAL,votes INTEGER)")
                db.execute("INSERT INTO episodes VALUES(?,?,?,?,?,?,?,?,?)",tuple(rows()[0].values()))
            token=sn.file_token(p)
            self.assertEqual(sn.read_local_rows(p,SID),("build1",rows()))
            self.assertEqual(sn.file_token(p),token)

if __name__=="__main__":
    unittest.main()
