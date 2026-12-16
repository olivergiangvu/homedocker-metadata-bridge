import copy
import datetime as dt
import hashlib
import json
import unittest

import identity_apply as a
import identity_review as rev

SID="tt1000"
EID="tt2000"
SOURCE="a"*64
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

def record(v=None,r=None,**kw):
    item=dict(identity=rev.fingerprint(v or video(),r or row()),
              decision="approved",reviewer="fixture operator",evidence_ref="fixture corroboration")
    item.update(kw)
    return item

def packet(records=None,**kw):
    p=dict(schema=2,policy=a.POLICY,source_revision=SOURCE,
           groups={SID:[record()] if records is None else records})
    p.update(kw)
    return json.dumps(p).encode()

class ApplyTests(unittest.TestCase):
    def run_apply(self,vs=None,rs=None,raw=None,**kw):
        m=dict(id=SID,videos=[video()] if vs is None else vs,description="preserve")
        rows=[row()] if rs is None else rs
        raw=packet() if raw is None else raw
        opts=dict(enabled=True,expected_sha=hashlib.sha256(raw).hexdigest(),
                  source_revision=SOURCE,today=TODAY,min_votes=20)
        opts.update(kw)
        before=copy.deepcopy((m,rows))
        result,stats=a.apply(m,SID,rows,raw,**opts)
        self.assertEqual(before,(m,rows))
        return m,result,stats

    def test_reviewed_cross_slot_rating_only(self):
        m,o,s=self.run_apply()
        self.assertEqual(s["added"],1)
        self.assertEqual(o["videos"][0]["rating"],8.2)
        self.assertEqual(o["videos"][0]["ratingSource"],"imdb")
        clean=copy.deepcopy(o)
        for k in ("rating","ratingSource"):
            clean["videos"][0].pop(k)
        self.assertEqual(clean,m)

    def test_default_disabled_no_packet_read(self):
        m={"id":SID}
        result,stats=a.apply(m,SID,None,None)
        self.assertIs(result,m)
        self.assertEqual(stats["disabled"],1)

    def test_wrong_hash_or_source_or_schema(self):
        for kwargs in (dict(expected_sha="b"*64),dict(source_revision="b"*64),
                       dict(raw=packet(schema=1)),dict(raw=packet(policy="other"))):
            m,o,s=self.run_apply(**kwargs)
            self.assertIs(m,o)

    def test_pending_or_bad_evidence_not_authorized(self):
        for r in (record(decision="pending"),record(reviewer=""),record(evidence_ref=" ")):
            m,o,s=self.run_apply(raw=packet([r]))
            self.assertIs(m,o)

    def test_duplicate_claims_and_json_keys(self):
        for raw in (packet([record(),record()]),b'{"schema":2,"schema":2}'):
            m,o,s=self.run_apply(raw=raw)
            self.assertIs(m,o)

    def test_exact_fingerprint_stale_title_or_row(self):
        for kwargs in (dict(vs=[video(title="Different")]),dict(rs=[row(original_title="Changed")])):
            m,o,s=self.run_apply(**kwargs)
            self.assertIs(m,o)

    def test_score_refresh_and_threshold(self):
        m,o,s=self.run_apply(rs=[row(rating=9.1,votes=40)])
        self.assertEqual(o["videos"][0]["rating"],9.1)
        for r in (row(votes=19),row(rating=0),row(votes=True),row(rating=float("inf"))):
            m,o,s=self.run_apply(rs=[r])
            self.assertIs(m,o)

    def test_explicit_conflict_and_ambiguity(self):
        for kwargs in (dict(vs=[video(_imdbId="tt9999")]),
                       dict(rs=[row(),row(episode_id="tt2001",rating=None,votes=None)]),
                       dict(vs=[video(),video()])):
            m,o,s=self.run_apply(**kwargs)
            self.assertIs(m,o)

    def test_strict_airing(self):
        for value in ("2024-01-01garbage","2026-12-16T01:00:00Z","2026-12-17",
                      "2024-01-01T00:00:00+02:00"):
            v=video(released=value)
            m,o,s=self.run_apply(vs=[v],raw=packet([record(v)]))
            self.assertIs(m,o)
        m,o,s=self.run_apply(vs=[video(available=False)])
        self.assertIs(m,o)

    def test_existing_rating_preserved(self):
        v=video(rating=7.3,_imdbId=EID,ratingSource="native")
        m,o,s=self.run_apply(vs=[v])
        self.assertIs(m,o)
        self.assertEqual(o["videos"][0]["rating"],7.3)

    def test_unknown_existing_rating_blocks_series(self):
        m,o,s=self.run_apply(vs=[video(),video(2,title="Unknown",rating=9)])
        self.assertIs(m,o)

    def test_known_existing_rating_distinct_or_conflicting(self):
        old=video(2,title="Known",rating=7.1,_imdbId="tt2001")
        other=row(episode_id="tt2001",episode=43,title="Known",original_title="Known")
        m,o,s=self.run_apply(vs=[video(),old],rs=[row(),other])
        self.assertEqual(s["added"],1)
        self.assertEqual(o["videos"][1],old)
        m,o,s=self.run_apply(vs=[video(),video(2,title="Other",rating=9,_imdbId=EID)])
        self.assertIs(m,o)

    def test_atomic_series_rejection(self):
        v2=video(2,title="Second")
        r2=row(episode_id="tt2001",episode=43,title="Second",original_title="Second")
        raw=packet([record(),record(v2,r2)])
        m,o,s=self.run_apply(vs=[video(),v2],rs=[row(),dict(r2,votes=19)],raw=raw)
        self.assertIs(m,o)

    def test_packet_size_limit(self):
        m,o,s=self.run_apply(raw=b"x"*(a.MAX_PACKET+1))
        self.assertIs(m,o)

if __name__=="__main__":
    unittest.main()
