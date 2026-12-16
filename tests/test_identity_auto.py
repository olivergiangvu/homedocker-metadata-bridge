import copy
import datetime as dt
import unittest

import identity_auto as auto

SID="tt1000"
EID="tt2000"
TODAY=dt.date(2026,12,16)

def video(e=1,**kw):
    v=dict(id=f"{SID}:2:{e}",season=2,episode=e,title="New Journey",
           released="2024-01-01T12:00:00Z",available=True)
    v.update(kw)
    return v

def row(**kw):
    r=dict(parent_id=SID,episode_id=EID,season=1,episode=42,
           title="Different Language",original_title="Different Language",
           year=2024,rating=8.2,votes=20)
    r.update(kw)
    return r

class AutoTests(unittest.TestCase):
    def check(self,vs=None,rs=None,**kw):
        m={"id":SID,"videos":[video(_imdbId=EID)] if vs is None else vs}
        rows=[row()] if rs is None else rs
        original=copy.deepcopy((m,rows))
        p,s=auto.classify(m,SID,rows,today=TODAY,**kw)
        self.assertEqual((m,rows),original)
        for x in p:
            self.assertNotIn("rating",x)
            self.assertNotIn("decision",x)
            self.assertNotIn("reviewer",x)
        return p,s

    def test_explicit_cross_slot(self):
        p,s=self.check()
        self.assertEqual(s["explicit_id_qualified"],1)
        self.assertEqual(p[0]["episode_id"],EID)
        self.assertEqual(p[0]["sh_slot"],(2,1))
        self.assertEqual(p[0]["imdb_slot"],(1,42))

    def test_named_match_pending_only(self):
        p,s=self.check([video()],[row(title="New Journey")])
        self.assertEqual(s["title_year_pending"],1)
        self.assertEqual(s["explicit_id_qualified"],0)

    def test_offset_date_only_never_qualifies(self):
        p,s=self.check([video()],[row()])
        self.assertEqual(p,[])

    def test_existing_unknown_blocks_explicit_not_pending_title(self):
        p,s=self.check([video(_imdbId=EID),video(2,title="Unknown",rating=9)])
        self.assertEqual(s["automatic_series_blocked"],1)
        self.assertEqual(s["explicit_id_pending"],1)
        self.assertEqual(s["explicit_id_qualified"],0)

    def test_existing_exact_distinct_can_qualify(self):
        p,s=self.check([video(_imdbId=EID),video(2,title="Known",rating=9,_imdbId="tt2001")],
            [row(),row(episode_id="tt2001",episode=43,title="Known",original_title="Known")])
        self.assertEqual(s["explicit_id_qualified"],1)
        self.assertEqual(s["shadow_existing_rating_preserved"],1)

    def test_competing_claim_including_special_and_future(self):
        for other in (video(2,_imdbId=EID,title="Other"),
                      video(2,_imdbId=EID,title="Other",season=0,id=SID+":0:2"),
                      video(2,_imdbId=EID,title="Other",released="2027-01-01"),
                      video(2,_imdbId=EID,title="Other",rating=8.1)):
            p,s=self.check([video(_imdbId=EID),other])
            self.assertEqual(s["explicit_id_qualified"],0)

    def test_conflicting_explicit_fields(self):
        p,s=self.check([video(_imdbId=EID,ids={"imdb":"tt9999"})])
        self.assertEqual(p,[])
        p,s=self.check([video(_imdbId=EID,imdbId="malformed")])
        self.assertEqual(p,[])
        p,s=self.check([video(_imdbId=EID),video(2,title="Other",imdbId="bad")])
        self.assertEqual(s["explicit_id_qualified"],0)

    def test_explicit_title_conflict(self):
        p,s=self.check([video(_imdbId=EID)],
            [row(),row(episode_id="tt2001",episode=43,title="New Journey")])
        self.assertEqual(p,[])

    def test_ambiguity_and_parent_conflict(self):
        for rs in ([row(),row(episode_id="tt2001",rating=None,votes=None)],
                   [row(),row(episode=43)], [row(parent_id="tt9999")]):
            p,s=self.check(rs=rs)
            self.assertEqual(p,[])

    def test_duplicate_video_or_slot(self):
        for vs in ([video(_imdbId=EID),video(2,id=SID+":2:1",title="Other")],
                   [video(_imdbId=EID),video(title="Other")]):
            p,s=self.check(vs)
            self.assertEqual(s["explicit_id_qualified"],0)

    def test_strict_date(self):
        for fields in (dict(released="2024-01-01junk"),dict(released="2026-12-16"),
                       dict(released="2024-01-01T00:00:00+02:00"),
                       dict(airDate="2024-01-02"),dict(available=False)):
            p,s=self.check([video(_imdbId=EID,**fields)])
            self.assertEqual(p,[])

    def test_rating_policy(self):
        for r in (row(votes=19),row(votes=True),row(rating=0),row(year=2023)):
            p,s=self.check(rs=[r])
            self.assertEqual(p,[])
        self.assertEqual(self.check(min_votes=19)[0],[])

    def test_no_external_provider_lane(self):
        p,s=self.check([video(trakt_id=99,tmdb_id=100)],[row()])
        self.assertEqual(p,[])

if __name__=="__main__":
    unittest.main()
