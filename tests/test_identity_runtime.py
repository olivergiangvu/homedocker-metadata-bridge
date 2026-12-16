import copy
import json
import os
import threading
import time
import unittest
from unittest.mock import patch

import identity_runtime as rt

SID="tt1000"
GEN=("a"*64,(1,2,3,4),(1,5,6,7),"2026-12-16")

def meta(sid=SID):
    return {"id":sid,"description":"private body","videos":[{"id":sid+":2:1",
            "season":2,"episode":1,"title":"New Journey","released":"2024-01-01T12:00:00Z",
            "thumbnail":"https://example.invalid/signed","description":"not needed"}]}

def rows(sid=SID):
    return [{"parent_id":sid,"episode_id":"tt2001","season":1,"episode":41,
             "title":"New Journey","original_title":"New Journey","year":2024,"rating":8.2,"votes":20}]

class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.gen=GEN
        self.calls=[]
    def create(self,loader=None):
        def default(sid):
            self.calls.append(sid)
            return "fixture",rows(sid)
        w=rt.RuntimeShadow(lambda:self.gen,loader or default,20)
        self.addCleanup(w.close,2)
        w.start()
        return w
    def submit(self,w,m=None,sid=SID,expected=None):
        limit=time.monotonic()+2
        while time.monotonic()<limit:
            v=w.submit(sid,m or meta(sid),expected or self.gen,60)
            if v!="busy":
                return v
            time.sleep(.001)
        self.fail("contention")
    def await_count(self,w,key,count=1):
        limit=time.monotonic()+3
        while time.monotonic()<limit:
            if w.snapshot().get(key,0)>=count:
                return w.snapshot()
            time.sleep(.002)
        self.fail("worker did not finish: "+key)
    def test_projection_and_immutable_source(self):
        m=meta()
        m["videos"][0].update(rating=8.7,streams=[{"url":"secret"}],ids={"imdb":"tt2001","tmdb":99})
        before=copy.deepcopy(m)
        p=json.loads(rt.projection(m,SID))
        self.assertEqual(m,before)
        self.assertEqual(p["videos"][0]["rating"],1)
        self.assertEqual(p["videos"][0]["ids"],{"imdb":"tt2001"})
        for k in ("description","thumbnail","streams"):
            self.assertNotIn(k,p["videos"][0])
        self.assertNotIn("description",p)
    def test_dedup_and_pending_only(self):
        entered=threading.Event()
        release=threading.Event()
        def load(sid):
            self.calls.append(sid)
            entered.set()
            release.wait(3)
            return "fixture",rows(sid)
        w=self.create(load)
        self.addCleanup(release.set)
        m=meta()
        before=copy.deepcopy(m)
        self.assertEqual(self.submit(w,m),"queued")
        self.assertTrue(entered.wait(2))
        for _ in range(20):
            self.assertEqual(self.submit(w,m),"inflight")
        release.set()
        s=self.await_count(w,"completed")
        self.assertEqual(s["pending_candidates"],1)
        self.assertEqual(s["ratings_applied"],0)
        self.assertEqual(self.submit(w,m),"cached")
        self.assertEqual(self.calls,[SID])
        self.assertEqual(m,before)
    def test_generation_change_during_load(self):
        entered=threading.Event()
        release=threading.Event()
        def load(sid):
            entered.set()
            release.wait(3)
            return "fixture",rows(sid)
        w=self.create(load)
        self.addCleanup(release.set)
        self.assertEqual(self.submit(w),"queued")
        self.assertTrue(entered.wait(2))
        self.gen=(GEN[0],GEN[1],(1,99,6,7),GEN[3])
        release.set()
        s=self.await_count(w,"stale_dropped")
        self.assertEqual(s["pending_candidates"],0)
        self.assertEqual(s["cache_bytes"],0)
        self.assertEqual(self.submit(w,expected=GEN),"stale")
    def test_generation_hides_old_results(self):
        w=self.create()
        self.submit(w)
        self.await_count(w,"completed")
        self.gen=(GEN[0],GEN[1],GEN[2],"2026-12-17")
        self.assertEqual(w.snapshot()["pending_candidates"],0)
        self.assertEqual(self.submit(w),"queued")
        self.await_count(w,"completed",2)
    def test_bounds_and_invalid_parent(self):
        w=self.create()
        self.assertEqual(self.submit(w,meta("tt9999")),"ineligible")
        with patch.object(rt,"ENTRY_BYTES",16):
            self.assertEqual(self.submit(w),"ineligible")
        with patch.object(rt,"QUEUE_BYTES",16):
            self.assertEqual(self.submit(w),"full")
        self.assertEqual(w.snapshot()["queue_bytes"],0)
    def test_failure_cooldown(self):
        def load(sid):
            raise ValueError("secret fixture")
        w=self.create(load)
        self.submit(w)
        self.await_count(w,"failed")
        self.assertEqual(self.submit(w),"cooldown")
        self.assertNotIn("secret fixture",str(w.snapshot()))
    def test_existing_rating_preserved(self):
        w=self.create()
        m=meta()
        m["videos"][0]["rating"]=9
        self.submit(w,m)
        self.assertEqual(self.await_count(w,"completed")["pending_candidates"],0)
        self.assertEqual(m["videos"][0]["rating"],9)
    def test_runtime_hook_response_parity(self):
        # Import only with harmless local fixture URLs if needed by bridge.
        with patch.dict(os.environ,{"SH_MANIFEST_URL":"http://127.0.0.1:3232/a/manifest.json",
                                   "SH2_MANIFEST_URL":"http://127.0.0.1:3232/b/manifest.json"}):
            import bridge
        from unittest.mock import Mock
        payload={"meta":meta()}
        def build(media_id):
            bridge.DETAIL_TRACE.value["count"]=1
            return 200,payload
        fake=Mock()
        key=bridge.final_key(SID)
        with patch.object(bridge,"build_series_detail",side_effect=build), \
             patch.object(bridge,"FINAL_CACHE",Mock()), \
             patch.object(bridge,"IDENTITY_RUNTIME",None):
            baseline=bridge.compute_final(SID,key)
            with patch.object(bridge,"IDENTITY_RUNTIME",fake):
                self.assertEqual(bridge.compute_final(SID,key),baseline)
                fake.submit.assert_called_once()
                fake.submit.side_effect=RuntimeError("fixture")
                self.assertEqual(bridge.compute_final(SID,key),baseline)
        with patch.object(bridge,"FINAL_CACHE_ENABLED",True), \
             patch.object(bridge,"FINAL_CACHE",Mock()), \
             patch.object(bridge,"IDENTITY_RUNTIME",fake), \
             patch.object(bridge,"offer_identity_shadow") as offer:
            bridge.FINAL_CACHE.get_entry.return_value=(baseline[1],None)
            self.assertEqual(bridge.series_detail_response(SID),baseline)
            offer.assert_not_called()

if __name__=="__main__":
    unittest.main()
