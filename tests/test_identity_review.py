import copy
import datetime as dt
import unittest

import identity_review as ir

SID="tt1000"
EID="tt2000"
TODAY=dt.date(2026,12,16)

def video(e=1,**kw):
    v=dict(id=f"{SID}:2:{e}",season=2,episode=e,title="A New Journey",released="2024-01-01")
    v.update(kw)
    return v

def row(eid=EID,e=42,**kw):
    r=dict(parent_id=SID,episode_id=eid,season=1,episode=e,title="Different Language",
           original_title="Different Language",year=2024,rating=8.2,votes=20)
    r.update(kw)
    return r

def review(v,r,**kw):
    a=dict(identity=ir.fingerprint(v,r),decision="approved",reviewer="fixture",
           evidence_ref="synthetic fixture only")
    a.update(kw)
    return a

class ReviewTests(unittest.TestCase):
    def run_case(self,vs,rs,rs_review,**kw):
        m=dict(id=SID,videos=vs)
        before=copy.deepcopy((m,rs,rs_review))
        out,stats=ir.simulate(m,SID,rs,rs_review,today=TODAY,**kw)
        self.assertEqual((m,rs,rs_review),before)
        self.assertIsNot(m,out)
        for old,new in zip(m["videos"],out["videos"]):
            self.assertEqual({k:v for k,v in old.items() if k not in ("rating","ratingSource")},
                             {k:v for k,v in new.items() if k not in ("rating","ratingSource")})
        return out,stats
    def test_reviewed_localized_cross_slot(self):
        v,r=video(),row()
        o,s=self.run_case([v],[r],[review(v,r)])
        self.assertEqual(s["simulated_added"],1)
        self.assertEqual(o["videos"][0]["rating"],8.2)
        self.assertEqual(o["videos"][0]["ratingSource"],"imdb")
        self.assertNotIn("_imdbId",o["videos"][0])
    def test_unreviewed_title_never_added(self):
        v,r=video(),row(title="A New Journey")
        for reviews in ([],[review(v,r,decision="pending")],[review(v,r,reviewer="")]):
            o,s=self.run_case([v],[r],reviews)
            self.assertEqual(s["simulated_added"],0)
    def test_stale_review(self):
        v,r=video(),row()
        a=review(v,r)
        for v2,r2 in ((video(title="Changed"),r),(v,row(e=43)),(v,row(year=2025)),(v,row(original_title="Changed"))):
            _,s=self.run_case([v2],[r2],[a])
            self.assertEqual(s["simulated_added"],0)
    def test_score_refresh(self):
        v,r=video(),row()
        o,s=self.run_case([v],[row(rating=9.1,votes=50)],[review(v,r)])
        self.assertEqual(o["videos"][0]["rating"],9.1)
    def test_native_preserved(self):
        v,r=video(rating=7.7,ratingSource="native"),row()
        o,s=self.run_case([v],[r],[review(v,r)])
        self.assertEqual(o["videos"][0],v)
    def test_duplicate_claim(self):
        v,v2,r=video(),video(2,title="Second"),row()
        for a in ([review(v,r),review(v,r)],[review(v,r),review(v2,r)]):
            _,s=self.run_case([v,v2],[r],a)
            self.assertEqual(s["simulated_added"],0)
    def test_conflicting_existing_identity(self):
        r=row()
        for vs in ([video(_imdbId="tt999")],[video(),video(2,_imdbId=EID,title="Other",rating=8)],
                   [video(),dict(id=f"{SID}:0:1",season=0,episode=1,title="Special",_imdbId=EID)]):
            _,s=self.run_case(vs,[r],[review(vs[0],r)])
            self.assertEqual(s["simulated_added"],0)
    def test_eligibility(self):
        for v,r in ((video(released="2026-12-16"),row(year=2026)),(video(released="2027-01-01"),row(year=2027)),
                    (video(available=False),row()),(video(),row(votes=19)),(video(),row(parent_id="tt999")),
                    (video(id="tt1000:2:9"),row()),(video(),row(rating=0))):
            _,s=self.run_case([v],[r],[review(v,r)])
            self.assertEqual(s["simulated_added"],0)
    def test_ambiguous_imdb_slot(self):
        v,r=video(),row()
        _,s=self.run_case([v],[r,row("tt2001",rating=None,votes=None)],[review(v,r)])
        self.assertEqual(s["simulated_added"],0)
    def test_title_conflict(self):
        v,r=video(),row()
        _,s=self.run_case([v],[r,row("tt2001",e=43,title="A New Journey")],[review(v,r)])
        self.assertEqual(s["simulated_added"],0)

if __name__=="__main__":
    unittest.main()
