"""Regression tests for JSON report comparison and performance gates."""
import copy
import importlib.util
import json
import pathlib
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

spec=importlib.util.spec_from_file_location("audit_beta2_runtime",
    pathlib.Path(__file__).resolve().parents[1]/"scripts/audit_beta2_runtime.py")
audit=importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)

def report(mode="baseline"):
    return {"mode":mode,"state":{"built_at":"fixture","active_revision":"a"*64},
            "manifest":"m","catalog_search":{k:{"descriptor":"d","identities":"i","count":1}
                for k in ("catalog","search")},
            "series":{"tt1000":{"hash":"h"},"tt0388629":{"hash":"large","payload_bytes":1254892,"repeat_hits":7,"repeat_misses":0,"warm_median_ms":40.0}},"warm_median_ms":6.5}

class Beta2AuditTests(unittest.TestCase):
    def test_state_json_roundtrip(self):
        s={"ratings":{"status":"ready","min_votes":20,"built_at":"fixture"}}
        h={"status":"ok","version":"1.0.3"}
        source={"pending_restart":False,"applying":False,"activation_error":False,
                "active_revision":"a"*64}
        with patch.object(audit,"metrics",return_value=s),patch.object(audit,"get",side_effect=[(h,0),(source,0)]):
            _,state=audit.validate_state("baseline")
        self.assertEqual(json.loads(json.dumps(state)),state)
        b=report()
        a=report("off")
        a["state"]=state
        with redirect_stdout(StringIO()):
            audit.compare(json.loads(json.dumps(b)),a)

    def test_actual_snapshot_change_rejected(self):
        for field in ("built_at","active_revision"):
            b,a=report(),report("off")
            a["state"][field]="changed"
            with self.assertRaisesRegex(AssertionError,"source or DB snapshot changed"):
                audit.compare(b,a)

    def test_functional_mismatch_still_rejected(self):
        b,a=report(),report("on")
        a["series"]["tt1000"]["hash"]="changed"
        with self.assertRaises(AssertionError):
            audit.compare(b,a)

    def test_latency_miss_collects_without_qualification(self):
        b,a=report("off"),report("on")
        a["warm_median_ms"]=11.502
        with redirect_stdout(StringIO()):
            audit.compare(b,a)
        self.assertFalse(audit.performance_pass(b,a))
        a["warm_median_ms"]=10
        self.assertFalse(audit.performance_pass(b,a))
        a["warm_median_ms"]=9.99
        self.assertTrue(audit.performance_pass(b,a))
