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
