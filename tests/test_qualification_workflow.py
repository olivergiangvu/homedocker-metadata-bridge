import tempfile
import unittest
from pathlib import Path
from scripts import qualify_identity_review as q

def candidate(s,e):
    return {"sh_slot":[s,e],"video_id":f"tt0388629:{s}:{e}"}

class QualificationWorkflowTests(unittest.TestCase):
    def test_one_piece_samples_include_drift_region(self):
        a=[candidate(23,25),candidate(16,7),candidate(13,5),candidate(19,45)]
        self.assertEqual([x["sh_slot"] for x in q.choose(a,"tt0388629")],[[13,5],[16,7],[23,25]])

    def test_other_samples_sorted(self):
        a=[candidate(4,1),candidate(1,1),candidate(3,1)]
        self.assertEqual([x["sh_slot"] for x in q.choose(a,"tt9335498")],[[1,1],[3,1],[4,1]])

    def test_insufficient_sample_fails(self):
        with self.assertRaises(ValueError):
            q.choose([candidate(1,1)],"tt0388629")

    def test_private_packet_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"review.json"
            data={"schema":1,"baseline":q.BASELINE,"review_engine":q.REF,
                  "groups":{sid:[{"identity":{"parent_id":sid},"decision":"pending"} for _ in range(3)] for sid in q.SAMPLES}}
            q.write_packet(p,data)
            self.assertEqual(p.stat().st_mode & 0o777,0o600)
            self.assertEqual(q.read_packet(p),data)
            with self.assertRaises(FileExistsError):
                q.write_packet(p,data)
            data["groups"]["tt0388629"][0]["decision"]="invalid"
            q.write_packet(p,data,replace=True)
            self.assertEqual(p.stat().st_mode & 0o777,0o600)
            with self.assertRaises(ValueError):
                q.read_packet(p)
