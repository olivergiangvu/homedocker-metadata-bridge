import copy
import importlib.util
import pathlib
import unittest

spec=importlib.util.spec_from_file_location("batch",pathlib.Path(__file__).resolve().parents[1]/"scripts/probe_trakt_tmdb_batch.py")
batch=importlib.util.module_from_spec(spec)
spec.loader.exec_module(batch)

SID="tt1000"
def fixture():
    v={"id":SID+":3:1","season":3,"episode":1,"name":"Canonical Title","released":"2024-01-02T10:00:00Z"}
    m={"id":SID,"videos":[v]}
    rows=[{"parent_id":SID,"episode_id":"tt2000","season":1,"episode":32,"year":2024,"rating":8.4,"votes":20}]
    tr=[{"season":2,"number":5,"title":"Canonical Title","first_aired":"2024-01-02T10:00:00Z","ids":{"trakt":321,"imdb":"tt2000","tmdb":456}}]
    tm=[{"id":456,"season_number":2,"episode_number":5,"name":"Canonical Title","air_date":"2024-01-02"}]
    return m,rows,tr,tm

class BatchTests(unittest.TestCase):
    def evaluate(self,m,r,t,d):
        before=copy.deepcopy((m,r,t,d))
        s,p=batch.compare(m,SID,r,t,d)
        self.assertEqual(before,(m,r,t,d))
        return s,p
    def test_cross_layout(self):
        s,p=self.evaluate(*fixture())
        self.assertEqual(s["combined_cross_layout"],1)
        self.assertEqual(p,{SID+":3:1":"tt2000"})
    def test_tmdb_title_adds_candidate(self):
        m,r,t,d=fixture()
        t[0]["title"]="Different Translation"
        s,p=self.evaluate(m,r,t,d)
        self.assertEqual(s["incremental_via_tmdb"],1)
        self.assertEqual(s["trakt_only_candidates"],0)
    def test_no_episode_id_join(self):
        m,r,t,d=fixture()
        d[0]["id"]=999
        s,p=self.evaluate(m,r,t,d)
        self.assertEqual(s["trakt_only_candidates"],1)
        self.assertEqual(p,{})
    def test_date_only_and_conflicting_id(self):
        m,r,t,d=fixture()
        m["videos"][0]["name"]="Unrelated"
        self.assertEqual(self.evaluate(m,r,t,d)[1],{})
        m["videos"][0]["name"]="Canonical Title"
        m["videos"][0]["_imdbId"]="tt9999"
        self.assertEqual(self.evaluate(m,r,t,d)[1],{})
    def test_existing_rating_and_duplicate(self):
        m,r,t,d=fixture()
        m["videos"][0]["rating"]=9
        self.assertEqual(self.evaluate(m,r,t,d)[1],{})
        m,r,t,d=fixture()
        t.append(copy.deepcopy(t[0]))
        self.assertEqual(self.evaluate(m,r,t,d)[1],{})

    def test_rating_priority(self):
        m,r,t,d=fixture()
        t[0].update(rating=9.2,votes=100)
        d[0].update(vote_average=9.8,vote_count=100)
        vid=SID+":3:1"
        s,p=batch.rating_plan(m,SID,r,t,d)
        self.assertEqual(p[vid],{"rating":8.4,"ratingSource":"imdb"})
        r[0]["votes"]=19
        s,p=batch.rating_plan(m,SID,r,t,d)
        self.assertEqual(p[vid],{"rating":9.2,"ratingSource":"trakt"})
        t[0]["votes"]=19
        s,p=batch.rating_plan(m,SID,r,t,d)
        self.assertEqual(p[vid],{"rating":9.8,"ratingSource":"tmdb"})
        d[0]["vote_count"]=19
        self.assertEqual(batch.rating_plan(m,SID,r,t,d)[1],{})
        self.assertEqual(batch.rating_plan(m,SID,r,t,d,10)[1][vid]["ratingSource"],"trakt")

    def test_fallback_without_imdb_id_or_row(self):
        m,r,t,d=fixture()
        t[0]["ids"].pop("imdb")
        t[0].update(rating=8.3,votes=20)
        s,p=batch.rating_plan(m,SID,[],t,d)
        self.assertEqual(s["selected_without_imdb_id"],1)
        self.assertEqual(p[SID+":3:1"]["ratingSource"],"trakt")
        d[0].update(vote_average=8.5,vote_count=20)
        self.assertEqual(batch.rating_plan(m,SID,[],[],d)[1][SID+":3:1"]["ratingSource"],"tmdb")

    def test_fallback_no_wrong_episode(self):
        m,r,t,d=fixture()
        t[0].update(rating=9.0,votes=100)
        d[0].update(vote_average=9.0,vote_count=100)
        m["videos"][0]["name"]="Unrelated"
        self.assertEqual(batch.rating_plan(m,SID,[],t,d)[1],{})
        m["videos"][0]["name"]="Canonical Title"
        m["videos"][0]["_imdbId"]="tt9999"
        self.assertEqual(batch.rating_plan(m,SID,[],t,d)[1],{})
        m["videos"][0].pop("_imdbId")
        m["videos"][0]["rating"]=7.5
        self.assertEqual(batch.rating_plan(m,SID,[],t,d)[1],{})

    def test_fallback_rejects_duplicate_and_provider_conflict(self):
        m,r,t,d=fixture()
        t[0].update(rating=9.0,votes=100)
        d[0].update(vote_average=9.0,vote_count=100)
        d[0]["air_date"]="2024-01-03"
        self.assertEqual(batch.rating_plan(m,SID,[],t,d)[1],{})
        d[0]["air_date"]="2024-01-02"
        t.append(copy.deepcopy(t[0]))
        self.assertEqual(batch.rating_plan(m,SID,[],t,d)[1],{})

    def test_full_show_flatten_and_detached_application(self):
        m,r,t,d=fixture()
        t[0].update(rating=9.0,votes=30)
        rows=batch.full_trakt_episodes([{"number":2,"episodes":t}])
        self.assertEqual(rows,t)
        _,plan=batch.rating_plan(m,SID,r,rows,[],20)
        original=copy.deepcopy(m)
        out=batch.apply_detached(m,plan)
        self.assertEqual(m,original)
        self.assertEqual(out["videos"][0]["rating"],8.4)
        self.assertEqual(out["videos"][0]["ratingSource"],"imdb")
        out["videos"][0].pop("rating")
        out["videos"][0].pop("ratingSource")
        self.assertEqual(out,m)

    def test_incomplete_full_payload_and_invalid_plan(self):
        m,r,t,d=fixture()
        with self.assertRaises(ValueError):
            batch.full_trakt_episodes([{"number":2,"episodes":t}])
        with self.assertRaises(ValueError):
            batch.apply_detached(m,{"missing":{"rating":8.4,"ratingSource":"imdb"}})
        m["videos"][0]["rating"]=7.5
        with self.assertRaises(ValueError):
            batch.apply_detached(m,{SID+":3:1":{"rating":8.4,"ratingSource":"imdb"}})
