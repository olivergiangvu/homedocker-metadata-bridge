import copy
import datetime as dt
import unittest
import identity_trakt_shadow as ts

SID="tt1000"
EID="tt2000"
TODAY=dt.date(2026,12,16)

def v(e=1,**kw):
    x=dict(id=f"{SID}:3:{e}",season=3,episode=e,title="New Journey",released="2024-01-01T12:00:00Z")
    x.update(kw)
    return x

def row(**kw):
    x=dict(parent_id=SID,episode_id=EID,season=1,episode=42,title="Different Language",
           original_title="Different Language",year=2024,rating=8.2,votes=20)
    x.update(kw)
    return x

def ep(**kw):
    x=dict(season=2,number=99,title="New Journey",first_aired="2024-01-01T12:00:00Z",
           ids=dict(imdb=EID,trakt=123))
    x.update(kw)
    return x

class TraktShadowTests(unittest.TestCase):
    def probe(self,vs=None,rs=None,seasons=None,show=None):
        meta=dict(id=SID,videos=[v()] if vs is None else vs)
        rows=[row()] if rs is None else rs
        seasons={2:[ep()]} if seasons is None else seasons
        show=dict(ids=dict(imdb=SID,trakt=321)) if show is None else show
        before=copy.deepcopy((meta,rows,seasons,show))
        result=ts.correlate(meta,SID,rows,show,seasons,today=TODAY)
        self.assertEqual(before,(meta,rows,seasons,show))
        return result
    def test_cross_layout_localized(self):
        p,s=self.probe()
        self.assertEqual(len(p),1)
        self.assertEqual(p[0]["sh_slot"],(3,1))
        self.assertEqual(p[0]["imdb_slot"],(1,42))
        self.assertEqual(p[0]["provider_slot"],(2,99))
        self.assertEqual(p[0]["episode_id"],EID)
        self.assertEqual(p[0]["decision"],"pending")
        self.assertEqual(s["review_candidates"],1)
    def test_parent_mismatch(self):
        self.assertFalse(self.probe(show={"ids":{"imdb":"tt9999","trakt":321}})[0])
        self.assertFalse(self.probe(rs=[row(parent_id="tt9999")])[0])
    def test_date_only_and_generic(self):
        for title in ("Other Journey","Episode 99",""):
            self.assertFalse(self.probe(seasons={2:[ep(title=title)]})[0])
        self.assertFalse(self.probe(vs=[v(title="Episode 99")],seasons={2:[ep(title="Episode 99")]})[0])
    def test_day_conflict_and_future(self):
        for value in ("2024-01-02T12:00:00Z","2024-01-01","bad"):
            self.assertFalse(self.probe(seasons={2:[ep(first_aired=value)]})[0])
        date="2026-12-16T12:00:00Z"
        self.assertFalse(self.probe(vs=[v(released=date)],rs=[row(year=2026)],seasons={2:[ep(first_aired=date)]})[0])
    def test_utc_day(self):
        p,_=self.probe(seasons={2:[ep(first_aired="2024-01-02T00:30:00+02:00")]})
        self.assertEqual(len(p),1)
    def test_duplicate_provider_claims(self):
        for other in (ep(number=100),ep(number=100,ids={"imdb":"tt2001","trakt":124}),
                      ep(title="Different",ids={"imdb":"tt2001","trakt":123})):
            self.assertFalse(self.probe(seasons={2:[ep(),other]})[0])
    def test_duplicate_canonical_claims(self):
        self.assertFalse(self.probe(vs=[v(),v(2)])[0])
        self.assertFalse(self.probe(vs=[v(),v(2,title="Other",_imdbId=EID,rating=8)])[0])
    def test_explicit_conflict(self):
        self.assertFalse(self.probe(vs=[v(_imdbId="tt9999")])[0])
    def test_rating_and_local_ambiguity(self):
        for rs in ([row(votes=19)],[row(rating=0)],[row(),row(episode_id="tt2001",rating=None,votes=None)]):
            self.assertFalse(self.probe(rs=rs)[0])
        self.assertFalse(self.probe(vs=[v(rating=7.2)])[0])
    def test_layout_and_specials(self):
        self.assertFalse(self.probe(seasons={3:[ep()]})[0])
        self.assertFalse(self.probe(seasons={0:[ep(season=0)]})[0])
        self.assertFalse(self.probe(vs=[v(id="wrong")])[0])
    def test_no_approval_or_rating_output(self):
        p,_=self.probe()
        self.assertEqual(p[0]["evidence"],"trakt_title_day_id_review")
        self.assertNotIn("rating",p[0])
        self.assertNotIn("reviewer",p[0])
        self.assertNotIn("evidence_ref",p[0])

if __name__=="__main__":
    unittest.main()
