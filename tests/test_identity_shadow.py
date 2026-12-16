import copy
import datetime as dt
import unittest
from unittest.mock import patch

import identity_shadow as sh

SID = "tt1000"
EID = "tt2000"
TODAY = dt.date(2026, 12, 16)

def video(s=2,e=1,title="A New Journey",**kw):
    v = dict(season=s, episode=e, id=f"{SID}:{s}:{e}", title=title, released="2024-01-01")
    v.update(kw)
    return v

def row(eid=EID,s=1,e=42,title="A New Journey",**kw):
    r = dict(parent_id=SID, episode_id=eid, season=s, episode=e, title=title,
             original_title=title, year=2024, rating=8.2, votes=20)
    r.update(kw)
    return r

def run(videos, rows, **kw):
    m = dict(id=SID, videos=videos)
    m.update(kw)
    before = copy.deepcopy((m, rows))
    result = sh.propose(m,SID,rows,today=TODAY)
    assert (m,rows) == before
    return result

class ShadowTests(unittest.TestCase):
    def test_title_candidate_not_mutation(self):
        p,c=run([video()],[row()])
        self.assertEqual(len(p),1)
        self.assertEqual(p[0],dict(video_id=SID+":2:1",sh_slot=(2,1),imdb_slot=(1,42),episode_id=EID,evidence="title_year_review"))
        self.assertEqual(c["cross_slot"],1)
        self.assertNotIn("rating",p[0])

    def test_explicit_cross_slot(self):
        p,c=run([video(title="Different Language",_imdbId=EID)],[row()])
        self.assertEqual(p[0]["evidence"],"explicit_id")

    def test_parent_conflicts(self):
        self.assertFalse(run([video()],[row(parent_id="tt999")])[0])
        self.assertFalse(run([video()],[row()],ids={"imdb":"tt999"})[0])

    def test_explicit_conflicts(self):
        self.assertFalse(run([video(_imdbId="tt999")],[row()])[0])
        self.assertFalse(run([video(_imdbId=EID,imdbId="tt999")],[row()])[0])
        self.assertFalse(run([video(_imdbId=SID)],[row()])[0])
        self.assertFalse(run([video(_imdbId="tt999")],[row(),row("tt999",e=43,title="Other")])[0])

    def test_duplicate_slots_and_ids(self):
        self.assertFalse(run([video(),video(title="Other")],[row()])[0])
        self.assertFalse(run([video()],[row(),row(e=43)])[0])
        self.assertFalse(run([video()],[row(),row("tt999",title="Other",rating=None,votes=None)])[0])

    def test_multiple_sh_claimants(self):
        self.assertFalse(run([video(),video(e=2,title="Other",_imdbId=EID)],[row()])[0])
        self.assertFalse(run([video(),video(e=2)],[row()])[0])
        self.assertFalse(run([video(),video(s=0,e=1,_imdbId=EID,title="Special")],[row()])[0])
        self.assertFalse(run([video(),video(s=0,e=1)],[row()])[0])

    def test_rated_slot_reservation(self):
        self.assertFalse(run([video(),video(s=1,e=42,title="Native",rating=9)],[row()])[0])
        self.assertFalse(run([video(rating=9)],[row()])[0])
        self.assertFalse(run([video(),video(e=2,title="A New Journey",rating=9)],[row()])[0])

    def test_title_ambiguity(self):
        self.assertFalse(run([video()],[row(),row("tt999",e=43)])[0])

    def test_generic_rejection(self):
        for title in ("Episode 2","S01E02","S01 E02","第2話","제2화","Tập 2","2","Untitled","TBA"):
            with self.subTest(title=title):
                self.assertFalse(run([video(title=title)],[row(title=title)])[0])

    def test_airing_and_votes(self):
        for kwargs in (dict(released="2027-01-01"),dict(released=None),dict(available=False),dict(released="2025-01-01")):
            self.assertFalse(run([video(**kwargs)],[row()])[0])
        for kwargs in (dict(votes=19),dict(votes=None),dict(rating=0),dict(rating=True)):
            self.assertFalse(run([video()],[row(**kwargs)])[0])

    def test_canonical_and_special(self):
        self.assertFalse(run([video(id=SID+":2:99")],[row()])[0])
        self.assertFalse(run([video(s=0)],[row()])[0])

    def test_no_offset_inference(self):
        self.assertFalse(run([video(title="Unrelated")],[row()])[0])

    def test_bounds_and_policy(self):
        with patch.object(sh,"MAX_ROWS",1):
            self.assertFalse(run([video(),video(e=2)],[row()])[0])
            self.assertFalse(run([video()],[row(),row(e=43)])[0])
        self.assertFalse(sh.propose({"id":SID,"videos":[video()]},SID,[row()],today=TODAY,min_votes=19)[0])

    def test_many_duplicate_titles(self):
        rows=[row("tt"+str(3000+i),e=i+1) for i in range(1000)]
        videos=[video(e=i+1) for i in range(1000)]
        self.assertFalse(run(videos,rows)[0])

    def test_reorder_independent(self):
        v=[video(),video(e=2,title="Second Story")]
        r=[row(),row("tt2001",e=43,title="Second Story")]
        a,_=run(v,r)
        b,_=run(v[::-1],r[::-1])
        self.assertEqual(sorted(a,key=lambda x:x["video_id"]),sorted(b,key=lambda x:x["video_id"]))

if __name__=="__main__":
    unittest.main()
