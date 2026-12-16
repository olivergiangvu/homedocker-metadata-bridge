import copy
import datetime as dt
import importlib.util
import pathlib
import unittest

spec=importlib.util.spec_from_file_location("audit_beta3_auto",
    pathlib.Path(__file__).resolve().parents[1]/"scripts/audit_beta3_auto.py")
audit=importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)

SID="tt1000"
TODAY=dt.date(2026,12,16)

def meta():
    return {"id":SID,"videos":[{"id":SID+":2:1","season":2,"episode":1,
        "title":"New Journey","released":"2024-01-01T12:00:00Z","_imdbId":"tt2000"}]}

def rows():
    return [{"parent_id":SID,"episode_id":"tt2000","season":1,"episode":42,
        "title":"Other Language","original_title":"Other Language","year":2024,
        "rating":8.2,"votes":20}]

class OriginTests(unittest.TestCase):
    def test_explicit_provenance_positive(self):
        raw=meta()
        agg=copy.deepcopy(raw)
        agg["description"]="different description"
        c=audit.analyze(raw,agg,SID,rows(),today=TODAY)
        self.assertEqual(c["origin_matched"],1)
        self.assertEqual(c["explicit_id_qualified"],1)
        self.assertEqual(c["unrated_with_source_explicit_id"],1)
        self.assertEqual(raw,meta())

    def test_aggregate_injected_id_rejected(self):
        raw=meta()
        agg=copy.deepcopy(raw)
        raw["videos"][0].pop("_imdbId")
        self.assertEqual(audit.analyze(raw,agg,SID,rows(),today=TODAY),{"origin_mismatch":1})

    def test_identity_changes_rejected(self):
        for key,value in (("id",SID+":2:2"),("episode",2),("title","Changed"),
            ("released","2024-01-02"),("available",False),("imdbId","bad")):
            raw=meta()
            agg=copy.deepcopy(raw)
            agg["videos"][0][key]=value
            self.assertFalse(audit.origin_matches(raw,agg,SID))

    def test_rating_does_not_count_as_new(self):
        raw=meta()
        agg=copy.deepcopy(raw)
        agg["videos"][0]["rating"]=8.2
        c=audit.analyze(raw,agg,SID,rows(),today=TODAY)
        self.assertEqual(c["origin_matched"],1)
        self.assertEqual(c["existing_rated"],1)
        self.assertEqual(c["explicit_id_qualified"],0)

    def test_named_candidate_remains_pending(self):
        raw=meta()
        raw["videos"][0].pop("_imdbId")
        rr=rows()
        rr[0]["title"]="New Journey"
        c=audit.analyze(raw,copy.deepcopy(raw),SID,rr,today=TODAY)
        self.assertEqual(c["title_year_pending"],1)
        self.assertEqual(c["explicit_id_qualified"],0)

    def test_parent_and_order_parity(self):
        raw=meta()
        agg=copy.deepcopy(raw)
        agg["id"]="tt9999"
        self.assertFalse(audit.origin_matches(raw,agg,SID))
        agg=copy.deepcopy(raw)
        agg["videos"].append(copy.deepcopy(agg["videos"][0]))
        self.assertFalse(audit.origin_matches(raw,agg,SID))

if __name__=="__main__":
    unittest.main()
