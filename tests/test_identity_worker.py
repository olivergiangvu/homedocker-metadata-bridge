import datetime as dt
import json
import threading
import time
import unittest
from unittest.mock import patch

import identity_worker as iw

SID="tt1000"
REV="a"*64
REV2="b"*64

def proposal(sid=SID,e=1):
    return dict(video_id=f"{sid}:2:{e}",episode_id=f"tt{2000+e}",
                sh_slot=(2,e),imdb_slot=(1,e+40),evidence="title_year_review")

class WorkerTests(unittest.TestCase):
    def create(self,loader,**kw):
        w=iw.ShadowWorker(loader,**kw)
        self.addCleanup(w.close,1)
        return w

    def request(self,w,sid=SID,rev=REV):
        # A bookkeeping lock miss is a permitted immediate fail-open outcome.
        limit=time.monotonic()+2
        while time.monotonic()<limit:
            s,d=w.request(sid,rev)
            if s!="busy":
                return s,d
            time.sleep(.001)
        self.fail("bookkeeping contention")

    def result(self,w,sid=SID,rev=REV,expected="pending_evidence"):
        limit=time.monotonic()+3
        while time.monotonic()<limit:
            s,d=self.request(w,sid,rev)
            if s==expected:
                return d
            time.sleep(.002)
        self.fail("worker result not available: "+expected)

    def test_disabled_invalid_closed(self):
        w=self.create(lambda *_: [])
        self.assertEqual(w.request(SID,REV),("disabled",None))
        self.assertEqual(w.request("bad",REV),("invalid",None))
        self.assertEqual(w.request(SID,"bad"),("invalid",None))
        self.assertTrue(w.close())
        self.assertEqual(w.request(SID,REV),("disabled",None))
        with self.assertRaises(RuntimeError):
            w.start()

    def test_nonblocking_dedup_and_single_worker(self):
        entered=threading.Event()
        release=threading.Event()
        calls=[]
        def load(sid,rev):
            calls.append((sid,rev))
            entered.set()
            if not release.wait(3):
                raise ValueError("fixture timed out")
            return [proposal(sid)]
        w=self.create(load)
        self.addCleanup(release.set)
        w.start()
        w.start()
        self.assertEqual(self.request(w)[0],"queued")
        self.assertTrue(entered.wait(2))
        for _ in range(20):
            self.assertEqual(self.request(w),("inflight",None))
        self.assertEqual(len(calls),1)
        self.assertEqual(w.snapshot()["active"],1)
        release.set()
        data=self.result(w)
        self.assertIsInstance(data,bytes)
        self.assertEqual(json.loads(data)[0]["decision"],"pending")
        self.assertEqual(self.result(w),data)
        self.assertEqual(len(calls),1)

    def test_lock_contention_fail_open(self):
        w=self.create(lambda *_: [])
        entered=threading.Event()
        release=threading.Event()
        def hold():
            with w._cv:
                entered.set()
                release.wait(3)
        w.start()
        t=threading.Thread(target=hold)
        t.start()
        try:
            self.assertTrue(entered.wait(2))
            self.assertEqual(w.request(SID,REV),("busy",None))
        finally:
            release.set()
            t.join(2)

    def test_queue_bound(self):
        entered=threading.Event()
        release=threading.Event()
        def load(*_):
            entered.set()
            release.wait(3)
            return []
        w=self.create(load)
        self.addCleanup(release.set)
        w.start()
        self.request(w)
        self.assertTrue(entered.wait(2))
        for n in range(iw.MAX_PENDING):
            self.assertEqual(self.request(w,f"tt{5000+n}")[0],"queued")
        self.assertEqual(self.request(w,"tt9999"),("queue_full",None))
        self.assertEqual(w.snapshot()["queued_now"],iw.MAX_PENDING)
        self.assertEqual(self.request(w,"tt5000"),("inflight",None))

    def test_revision_and_generation_invalidation(self):
        entered=threading.Event()
        release=threading.Event()
        calls=[]
        def load(sid,rev):
            calls.append(rev)
            if len(calls)==1:
                entered.set()
                release.wait(3)
            return [proposal(sid,e=len(calls))]
        w=self.create(load)
        self.addCleanup(release.set)
        w.start()
        self.request(w)
        self.assertTrue(entered.wait(2))
        w.invalidate()
        self.assertEqual(self.request(w,rev=REV2)[0],"queued")
        release.set()
        data=self.result(w,rev=REV2)
        self.assertEqual(json.loads(data)[0]["episode_id"],"tt2002")
        self.assertEqual(w.snapshot()["discarded_stale"],1)
        self.assertEqual(self.request(w,rev=REV)[0],"queued")
        self.result(w,rev=REV)
        self.assertEqual(calls,[REV,REV2,REV])

    def test_ttl_and_cooldown(self):
        now=[100.]
        calls=[]
        def load(*_):
            calls.append(1)
            if len(calls)==1:
                raise OSError("private fixture")
            return [proposal()]
        w=self.create(load,clock=lambda:now[0])
        w.start()
        self.request(w)
        self.result(w,expected="cooldown")
        self.assertEqual(self.request(w),("cooldown",None))
        self.assertEqual(len(calls),1)
        now[0]+=iw.FAIL_TTL
        self.assertEqual(self.request(w)[0],"queued")
        self.result(w)
        now[0]+=iw.TTL
        self.assertEqual(self.request(w)[0],"queued")
        self.result(w)
        self.assertEqual(len(calls),3)
        self.assertNotIn("private fixture",str(w.snapshot()))

    def test_bounded_lru(self):
        w=self.create(lambda sid,rev:[proposal(sid)])
        with patch.object(iw,"MAX_ENTRIES",2),patch.object(iw,"MAX_CACHE_BYTES",300):
            w.start()
            for sid in ("tt1001","tt1002","tt1003"):
                self.result(w,sid)
            s=w.snapshot()
            self.assertLessEqual(s["entries"],2)
            self.assertLessEqual(s["cache_bytes"],300)
            self.assertGreaterEqual(s["evicted"],1)
            self.assertEqual(self.request(w,"tt1001")[0],"queued")

    def test_projection_no_ratings_or_approval(self):
        p=proposal()
        p.update(decision="approved",rating=9.9,reviewer="fixture",evidence_ref="secret")
        x=json.loads(iw.encode_pending(SID,[p]))[0]
        self.assertEqual(x["decision"],"pending")
        for k in ("rating","reviewer","evidence_ref"):
            self.assertNotIn(k,x)
        with self.assertRaises(ValueError):
            iw.encode_pending(SID,[p,p])
        with self.assertRaises(ValueError):
            iw.encode_pending(SID,[dict(p,evidence="trakt_title_day_id_review")])
        with patch.object(iw,"MAX_ENTRY_BYTES",1):
            with self.assertRaises(ValueError):
                iw.encode_pending(SID,[p])

    def test_shutdown_discards_inflight(self):
        entered=threading.Event()
        release=threading.Event()
        def load(*_):
            entered.set()
            release.wait(3)
            return [proposal()]
        w=self.create(load)
        self.addCleanup(release.set)
        w.start()
        self.request(w)
        self.assertTrue(entered.wait(2))
        self.assertFalse(w.close(0))
        self.assertEqual(w.request(SID,REV),("disabled",None))
        release.set()
        self.assertTrue(w.close(2))
        self.assertEqual(w.snapshot()["entries"],0)

    def test_synthetic_local_engine(self):
        meta={"id":SID,"videos":[{"id":SID+":2:1","season":2,"episode":1,
              "title":"New Journey","released":"2024-01-01T12:00:00Z"}]}
        rows=[{"parent_id":SID,"episode_id":"tt2001","season":1,"episode":41,
               "title":"New Journey","original_title":"New Journey","year":2024,
               "rating":8.2,"votes":20}]
        w=self.create(lambda sid,rev:iw.local_proposals(meta,sid,rows,today=dt.date(2026,12,16)))
        w.start()
        x=json.loads(self.result(w))
        self.assertEqual(len(x),1)
        self.assertEqual(x[0]["episode_id"],"tt2001")
        self.assertEqual(x[0]["decision"],"pending")
        self.assertNotIn("rating",meta["videos"][0])

if __name__=="__main__":
    unittest.main()
