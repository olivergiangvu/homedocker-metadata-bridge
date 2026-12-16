import copy
import datetime as dt
import unittest
from concurrent.futures import Future
from unittest.mock import patch
import provider_ratings as pr
from test_trakt_tmdb_batch import fixture,SID

class ProviderTests(unittest.TestCase):
    def test_live_kernel_projection(self):
        m,r,t,d=fixture()
        m["description"]="private"
        m["videos"][0]["streams"]=[{"url":"private"}]
        p=pr.projection(m,SID)
        self.assertNotIn("streams",p["videos"][0])
        self.assertNotIn("description",p)
        _,plan=pr.rating_plan(p,SID,r,t,[])
        self.assertEqual(plan,{SID+":3:1":{"rating":8.4,"ratingSource":"imdb"}})
        self.assertNotIn("rating",m["videos"][0])

    def test_priority_and_conflict(self):
        m,r,t,d=fixture()
        t[0].update(rating=9.0,votes=20)
        d[0].update(vote_average=9.5,vote_count=20)
        vid=SID+":3:1"
        self.assertEqual(pr.rating_plan(m,SID,r,t,d)[1][vid]["ratingSource"],"imdb")
        r[0]["votes"]=19
        self.assertEqual(pr.rating_plan(m,SID,r,t,d)[1][vid]["ratingSource"],"trakt")
        t[0]["votes"]=19
        self.assertEqual(pr.rating_plan(m,SID,r,t,d)[1][vid]["ratingSource"],"tmdb")
        m["videos"][0]["_imdbId"]="tt9999"
        self.assertEqual(pr.rating_plan(m,SID,r,t,d)[1],{})

    def test_complete_show_two_calls(self):
        m,r,t,d=fixture()
        t[0].update(rating=9.0,votes=20)
        class Client:
            trakt_key="fixture"
            tmdb_key=""
            deadline=float("inf")
            calls=[]
            def get(self,provider,path):
                self.calls.append((provider,path))
                if len(self.calls)==1:
                    return {"ids":{"imdb":SID,"trakt":1}}
                return [{"number":2,"episodes":t}]
        c=Client()
        plan=pr.resolve(m,SID,r,c,dt.date(2026,12,16),20,20,Future())
        self.assertEqual(len(plan),1)
        self.assertEqual(c.calls,[("trakt","/shows/"+SID),("trakt","/shows/1/seasons?extended=full,episodes")])

    def test_fail_open_and_no_work_for_native(self):
        m,r,t,d=fixture()
        m["videos"][0]["rating"]=8.1
        before=copy.deepcopy(m)
        with patch.object(pr.POOL,"submit") as submit:
            self.assertFalse(pr.enrich(m,SID,"missing",20,trakt_key="fixture"))
            submit.assert_not_called()
        self.assertEqual(m,before)

    def test_partial_tmdb_requires_same_slot_or_explicit_id(self):
        m,r,t,d=fixture()
        d[0].update(vote_average=8.5,vote_count=20)
        self.assertEqual(pr.rating_plan(m,SID,[],[],d)[1],{})
        m["videos"][0]["ids"]={"tmdb":456}
        self.assertEqual(pr.rating_plan(m,SID,[],[],d)[1][SID+":3:1"]["ratingSource"],"tmdb")

    def test_busy_is_retryable(self):
        m,r,t,d=fixture()
        outcome={}
        before=copy.deepcopy(m)
        with patch.object(pr.GATE,"acquire",return_value=False):
            self.assertFalse(pr.enrich(m,SID,"fixture",20,trakt_key="fixture",outcome=outcome))
        self.assertEqual(outcome,{"retry":True,"reason":"busy"})
        self.assertEqual(before,m)

    def test_completed_no_match_is_not_retryable(self):
        m,r,t,d=fixture()
        outcome={}
        f=Future()
        f.set_result(({},False))
        with patch.object(pr,"generation",return_value=(1,2,3,4)), patch.object(pr.POOL,"submit",return_value=f):
            self.assertFalse(pr.enrich(m,SID,"fixture",20,trakt_key="fixture",outcome=outcome))
        self.assertEqual(outcome,{"retry":False,"reason":"complete"})

    def test_failed_provider_is_retryable(self):
        m,r,t,d=fixture()
        outcome={}
        f=Future()
        f.set_result(({},True))
        with patch.object(pr,"generation",return_value=(1,2,3,4)), patch.object(pr.POOL,"submit",return_value=f):
            self.assertFalse(pr.enrich(m,SID,"fixture",20,trakt_key="fixture",outcome=outcome))
        self.assertEqual(outcome,{"retry":True,"reason":"provider_degraded"})

    def test_degraded_partial_result_preserves_primary(self):
        m,r,t,d=fixture()
        outcome={}
        f=Future()
        f.set_result(({SID+":3:1":{"rating":8.4,"ratingSource":"imdb"}},True))
        with patch.object(pr,"generation",return_value=(1,2,3,4)), patch.object(pr.POOL,"submit",return_value=f):
            self.assertEqual(pr.enrich(m,SID,"fixture",20,trakt_key="fixture",outcome=outcome),{"imdb":1})
        self.assertTrue(outcome["retry"])
        self.assertEqual(outcome["retry_ttl"],60)
        self.assertEqual(m["videos"][0]["rating"],8.4)

    def test_bounded_admission_wait_can_recover(self):
        m,r,t,d=fixture()
        f=Future()
        f.set_result(({SID+":3:1":{"rating":8.4,"ratingSource":"imdb"}},False))
        outcome={}
        with patch.object(pr.GATE,"acquire",side_effect=[False,True]) as acquire, patch.object(pr.GATE,"release"), patch.object(pr,"generation",return_value=(1,2,3,4)), patch.object(pr.POOL,"submit",return_value=f):
            self.assertEqual(pr.enrich(m,SID,"fixture",20,trakt_key="fixture",outcome=outcome),{"imdb":1})
        self.assertEqual(acquire.call_count,2)
        self.assertLessEqual(acquire.call_args.kwargs["timeout"],1.2)
        self.assertFalse(outcome["retry"])

    def test_cooldown_cannot_be_shortened_by_another_job(self):
        with patch.dict(pr.COOLDOWN,{"tmdb":0.0}):
            pr.cool("tmdb",300)
            first=pr.COOLDOWN["tmdb"]
            pr.cool("tmdb",30)
            self.assertGreaterEqual(pr.COOLDOWN["tmdb"],first)
            self.assertTrue(pr.cooling("tmdb"))

    def test_optional_tmdb_cooldown_preserves_primary(self):
        m,r,t,d=fixture()
        t[0].update(rating=9.0,votes=20)
        other=copy.deepcopy(m["videos"][0])
        other.update(id=SID+":3:2",episode=2,title="Unmatched",name="Unmatched")
        m["videos"].append(other)
        class Client:
            trakt_key="fixture"
            tmdb_key="fixture"
            deadline=float("inf")
            degraded=False
            calls=[]
            def get(self,provider,path):
                self.calls.append(provider)
                if len(self.calls)==1:
                    return {"ids":{"imdb":SID,"trakt":1,"tmdb":8}}
                return [{"number":2,"episodes":t}]
        c=Client()
        with patch.object(pr,"cooling",side_effect=lambda provider:provider=="tmdb"):
            plan=pr.resolve(m,SID,r,c,dt.date(2026,12,16),20,20,Future())
        self.assertEqual(len(plan),1)
        self.assertTrue(c.degraded)
        self.assertEqual(c.calls,["trakt","trakt"])
