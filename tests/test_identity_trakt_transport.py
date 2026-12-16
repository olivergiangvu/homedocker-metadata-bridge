import io
import json
import unittest
import urllib.error
from email.message import Message
from unittest.mock import patch

import identity_trakt_transport as tr
import identity_trakt_shadow as sh
import datetime as dt

KEY="a"*64
SID="tt1000"

class Reply(io.BytesIO):
    def __init__(self,request,data,status=200,url=None,headers=None):
        super().__init__(data)
        self.status=status
        self.url=url or request.full_url
        self.headers=headers or {}
    def geturl(self):
        return self.url

class Fake:
    def __init__(self,*items):
        self.items=list(items)
        self.calls=[]
        self.now=100.
    def open(self,request,timeout):
        self.calls.append((request,timeout))
        item=self.items.pop(0)
        if isinstance(item,int):
            headers=Message()
            if item==429:
                headers["Retry-After"]="120"
            raise urllib.error.HTTPError(request.full_url,item,"fixture",headers,io.BytesIO())
        if isinstance(item,Exception):
            raise item
        if isinstance(item,bytes):
            return Reply(request,item)
        return Reply(request,json.dumps(item).encode())

def show():
    return {"ids":{"imdb":SID,"trakt":123}}

def episode():
    return {"season":2,"number":99,"title":"New Journey",
            "first_aired":"2024-01-01T12:00:00Z","ids":{"imdb":"tt2000","trakt":456}}

class TransportTests(unittest.TestCase):
    def build(self,*items):
        fake=Fake(*items)
        obj=tr.Transport(KEY,policy_cleared=True,opener=fake.open,clock=lambda:fake.now)
        return obj,fake

    def test_default_disabled(self):
        f=Fake()
        with self.assertRaisesRegex(tr.TransportError,"policy_gate_closed"):
            tr.Transport(KEY,opener=f.open)
        self.assertEqual(f.calls,[])
        with self.assertRaisesRegex(tr.TransportError,"invalid_client_id"):
            tr.Transport("bad",policy_cleared=True,opener=f.open)

    def test_bound_paths_and_identity(self):
        t,f=self.build(show(),[episode()])
        self.assertEqual(t.show(SID),show())
        self.assertEqual(t.season(2),[episode()])
        self.assertEqual([r.full_url for r,_ in f.calls],[
            "https://api.trakt.tv/shows/tt1000",
            "https://api.trakt.tv/shows/123/seasons/2?extended=full"])
        for req,timeout in f.calls:
            self.assertEqual(req.get_method(),"GET")
            self.assertEqual(req.get_header("Trakt-api-key"),KEY)
            self.assertIsNone(req.get_header("Authorization"))
            self.assertLessEqual(timeout,5)

    def test_invalid_inputs_no_requests(self):
        t,f=self.build()
        for bad in ("../../other","https://example.com","tt1?x=1",None):
            with self.assertRaisesRegex(tr.TransportError,"invalid_parent"):
                t.show(bad)
        with self.assertRaisesRegex(tr.TransportError,"parent_not_bound"):
            t.season(2)
        self.assertEqual(f.calls,[])

    def test_parent_and_season_mismatch(self):
        t,f=self.build({"ids":{"imdb":"tt999","trakt":123}})
        with self.assertRaisesRegex(tr.TransportError,"parent_mismatch"):
            t.show(SID)
        with self.assertRaisesRegex(tr.TransportError,"transport_disabled"):
            t.show(SID)
        t,f=self.build(show(),[episode()])
        t.show(SID)
        with self.assertRaisesRegex(tr.TransportError,"season_mismatch"):
            t.season(3)

    def test_429_no_immediate_retry(self):
        t,f=self.build(429)
        with self.assertRaisesRegex(tr.TransportError,"http_429"):
            t.show(SID)
        with self.assertRaisesRegex(tr.TransportError,"backoff_active"):
            t.show(SID)
        self.assertEqual(len(f.calls),1)
        self.assertEqual(t._blocked_until,220)

    def test_restricted_or_redirect_status(self):
        for status in (401,403,302):
            t,f=self.build(status)
            with self.assertRaisesRegex(tr.TransportError,"http_"+str(status)):
                t.show(SID)
            with self.assertRaisesRegex(tr.TransportError,"transport_disabled"):
                t.show(SID)
            self.assertEqual(len(f.calls),1)

    def test_failure_backoff(self):
        for failure in (503,TimeoutError(),b"{bad json"):
            t,f=self.build(failure)
            with self.assertRaises(tr.TransportError):
                t.show(SID)
            with self.assertRaisesRegex(tr.TransportError,"backoff_active"):
                t.show(SID)
            self.assertEqual(len(f.calls),1)

    def test_caps(self):
        t,f=self.build(show(),[],[],[],[])
        t.show(SID)
        for n in range(1,5):
            t.season(n)
        with self.assertRaisesRegex(tr.TransportError,"batch_budget"):
            t.season(5)
        self.assertEqual(len(f.calls),5)
        t,f=self.build(b"x"*65)
        with patch.object(tr,"MAX_RESPONSE",64):
            with self.assertRaisesRegex(tr.TransportError,"response_budget"):
                t.show(SID)
        t,f=self.build(show(),[episode()])
        with patch.object(tr,"MAX_TOTAL",80):
            t.show(SID)
            with self.assertRaisesRegex(tr.TransportError,"response_budget"):
                t.season(2)

    def test_deadline(self):
        t,f=self.build()
        f.now+=21
        with self.assertRaisesRegex(tr.TransportError,"batch_deadline"):
            t.show(SID)
        self.assertEqual(f.calls,[])

    def test_end_to_end_synthetic(self):
        t,f=self.build(show(),[episode()])
        parent=t.show(SID)
        seasons={2:t.season(2)}
        meta={"id":SID,"videos":[{"id":SID+":3:1","season":3,"episode":1,
              "title":"New Journey","released":"2024-01-01T12:00:00Z"}]}
        rows=[{"parent_id":SID,"episode_id":"tt2000","season":1,"episode":42,
               "title":"Different Language","original_title":"Different Language",
               "year":2024,"rating":8.2,"votes":20}]
        p,c=sh.correlate(meta,SID,rows,parent,seasons,today=dt.date(2026,12,16))
        self.assertEqual(c["review_candidates"],1)
        self.assertEqual(p[0]["decision"],"pending")
        self.assertNotIn("rating",meta["videos"][0])
        self.assertEqual(len(f.calls),2)

if __name__=="__main__":
    unittest.main()
