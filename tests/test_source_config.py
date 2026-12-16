import importlib.util
import fcntl
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

import source_config as sc
import dashboard as d

SH="http://127.0.0.1:3232/secret-sh/manifest.json"
SH2="http://127.0.0.1:3232/secret-sh2/manifest.json"
NEW="http://127.0.0.1:3232/secret-new/manifest.json"
MANIFEST={"id":"test.addon","resources":["meta","catalog"],"catalogs":[]}


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)
        self.s=sc.Store(self.path,SH,SH2)

    def change(self,action,**kwargs):
        return self.s.change({"action":action,"revision":self.s.view()["revision"],**kwargs})

    def approve(self):
        lock=self.s.prepare_apply(self.s.view()["revision"])
        lock.close()
        self.s=sc.Store(self.path,SH,SH2)

    def test_defaults_and_token_private(self):
        self.assertEqual(list(self.s.bases()),["sh","tvdb"])
        self.assertFalse(self.s.path.exists())
        self.s.initialize_admin()
        token=self.s.token_path.read_text().strip()
        self.assertTrue(self.s.authorized("Bearer "+token))
        self.assertFalse(self.s.authorized("Bearer wrong"))
        self.assertEqual(self.s.token_path.stat().st_mode & 0o777,0o600)
        self.assertNotIn("secret-sh",json.dumps(self.s.view()))

    def test_add_stages_then_activates_without_changing_primary(self):
        with patch.object(sc,"probe",return_value=MANIFEST):
            v=self.change("add",name="Extra",url=NEW)
        sid=v["secondary"][-1]["id"]
        self.assertRegex(sid,r"^s[0-9a-f]{12}$")
        self.assertTrue(v["pending_restart"])
        self.assertNotIn(sid,self.s.bases())
        self.assertEqual(self.s.pending_path.stat().st_mode & 0o777,0o600)
        self.s=sc.Store(self.path,SH,SH2)
        self.s.activate_pending()
        self.assertNotIn(sid,self.s.bases())  # unrelated restart does not apply draft
        self.approve()
        self.s.activate_pending()
        self.assertIn(sid,self.s.bases())
        self.assertEqual(self.s.bases()["sh"],SH.removesuffix("/manifest.json"))
        self.assertFalse(self.s.view()["pending_restart"])
        self.assertNotIn("secret-new",json.dumps(self.s.view()))

    def test_edit_disable_delete_secondary(self):
        self.change("edit",id="tvdb",name="Renamed",url="")
        self.assertEqual(self.s.view()["secondary"][0]["name"],"Renamed")
        self.change("toggle",id="tvdb",enabled=False)
        self.approve()
        self.s.activate_pending()
        self.assertEqual(list(self.s.bases()),["sh"])
        self.change("delete",id="tvdb")
        self.approve()
        self.s.activate_pending()
        self.assertEqual(self.s.view()["secondary"],[])
        self.assertEqual(list(self.s.bases()),["sh"])

    def test_primary_required_and_no_automatic_promotion(self):
        for action,kw in (("delete",{}),("toggle",{"enabled":False}),("edit",{"name":"Other","url":NEW})):
            with self.assertRaises(sc.ConfigError):
                self.change(action,id="sh",**kw)
        with patch.object(sc,"probe",return_value=MANIFEST):
            self.change("edit",id="sh",name="Replacement",url=NEW,confirm_primary=True)
        self.approve()
        with patch.object(sc,"probe",side_effect=sc.ConfigError("unavailable")):
            self.s.activate_pending()
        self.assertTrue(self.s.activation_error)
        self.assertEqual(self.s.bases()["sh"],SH.removesuffix("/manifest.json"))
        self.change("discard")
        self.assertFalse(self.s.view()["pending_restart"])

    def test_manifest_copy_does_not_need_source_restart(self):
        v=self.change("manifest",url="https://example.invalid:18453")
        self.assertEqual(v["addon_manifest"],"https://example.invalid:18453/manifest.json")
        self.assertFalse(v["pending_restart"])
        self.assertFalse(self.s.pending_path.exists())
        self.change("edit",id="tvdb",name="Renamed")
        self.change("discard")
        self.assertEqual(self.s.view()["addon_manifest"],"https://example.invalid:18453/manifest.json")

    def test_unknown_origin_and_bad_urls_rejected_before_network(self):
        for url in ("https://unapproved.invalid/manifest.json","file:///manifest.json",
                    "http://user:pass@127.0.0.1:3232/manifest.json","http://127.0.0.1:18124/manifest.json",
                    "http://127.0.0.1:3232/x/../manifest.json","http://127.0.0.1:3232/manifest.json?token=x"):
            with patch.object(sc,"probe") as p:
                with self.assertRaises(sc.ConfigError):
                    self.change("add",name="bad",url=url)
                p.assert_not_called()

    def test_explicit_origin_approval_and_capability_validation(self):
        sc.atomic(self.s.origins_path,b'["https://approved.invalid"]')
        with patch.object(sc,"probe",return_value={"id":"mock","resources":["stream"]}):
            with self.assertRaises(sc.ConfigError):
                self.change("add",name="stream",url="https://approved.invalid/manifest.json")
        with patch.object(sc,"probe",return_value=MANIFEST):
            self.change("add",name="catalog",url="https://approved.invalid/manifest.json")

    def test_stale_revision_duplicate_and_failed_probe_do_not_write(self):
        stale=self.s.view()["revision"]
        self.change("edit",id="tvdb",name="Renamed")
        with self.assertRaises(sc.ConfigError):
            self.s.change({"action":"delete","id":"tvdb","revision":stale})
        before=self.s.pending_path.read_bytes()
        with self.assertRaises(sc.ConfigError):
            self.change("add",name="duplicate",url=SH)
        with patch.object(sc,"probe",side_effect=sc.ConfigError("unavailable")):
            with self.assertRaises(sc.ConfigError):
                self.change("add",name="new",url=NEW)
        self.assertEqual(self.s.pending_path.read_bytes(),before)

    def test_admin_http_origin_auth_and_read_only_get(self):
        self.s.initialize_admin()
        token=self.s.token_path.read_text().strip()
        with d.ConsoleServer(("127.0.0.1",0),d.handler({"SOURCE_STORE":self.s})) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                url="http://127.0.0.1:"+str(server.server_port)+"/ui/api/sources"
                host={"Host":"127.0.0.1:18124"}
                with urllib.request.urlopen(urllib.request.Request(url,headers=host)) as response:
                    data=json.load(response)
                self.assertNotIn("secret-sh",json.dumps(data))
                body=json.dumps({"action":"manifest","revision":data["revision"],"url":"https://example.invalid"}).encode()
                for origin,auth,code in (("http://evil.invalid","Bearer "+token,403),("http://127.0.0.1:18124","Bearer wrong",401)):
                    req=urllib.request.Request(url,data=body,headers={**host,"Origin":origin,"Authorization":auth,"Content-Type":"application/json"})
                    with self.assertRaises(urllib.error.HTTPError) as ex:
                        urllib.request.urlopen(req)
                    self.assertEqual(ex.exception.code,code)
                req=urllib.request.Request(url,data=body,headers={**host,"Origin":"http://127.0.0.1:18124","Authorization":"Bearer "+token,"Content-Type":"application/json"})
                with urllib.request.urlopen(req) as response:
                    self.assertEqual(json.load(response)["addon_manifest"],"https://example.invalid/manifest.json")
            finally:
                server.shutdown()
                thread.join(2)

    def test_generic_catalog_routing_keeps_legacy_id_and_avoids_metadata_mix(self):
        spec=importlib.util.spec_from_file_location("source_fixture_bridge",Path(__file__).resolve().parents[1]/"bridge.py")
        b=importlib.util.module_from_spec(spec)
        with patch.dict(os.environ,{"SH_MANIFEST_URL":SH,"SH2_MANIFEST_URL":SH2}):
            spec.loader.exec_module(b)
        sid="s0123456789ab"
        b.BASES[sid]=NEW.removesuffix("/manifest.json")
        catalog={"id":"extra","type":"series","name":"Supplement"}
        with patch.object(b,"request_json",side_effect=lambda provider,*args:{"catalogs":[catalog]} if provider==sid else {"catalogs":[]}):
            self.assertEqual(b.source_catalogs()[0]["id"],b.proxied_catalog_id(sid,"extra"))
            self.assertEqual(b.resolve_catalog("series",b.proxied_catalog_id(sid,"extra")),(sid,"extra"))
        payload={"metas":[{"id":"tt1234567","type":"series"}]}
        with patch.object(b,"request_json",return_value=payload),patch.object(b,"get_metadata",side_effect=AssertionError("unexpected detail lookup")):
            self.assertIs(b.passthrough_catalog(sid,"series","extra"),payload)
        del b.BASES[sid]
        self.assertIsNone(b.resolve_catalog("series",b.proxied_catalog_id(sid,"extra")))
        self.assertIsNone(b.request_json(sid,"manifest.json"))

    def test_apply_respects_scheduler_lock_and_stale_revision(self):
        self.change("toggle",id="tvdb",enabled=False)
        with (self.path/".scheduler.lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaisesRegex(sc.ConfigError,"refresh is running"):
                self.s.prepare_apply(self.s.view()["revision"])
        self.assertFalse(self.s.apply_path.exists())
        with self.assertRaises(sc.ConfigError):
            self.s.prepare_apply("stale")
        self.approve()
        self.s.activate_pending()
        self.assertFalse(self.s.view()["pending_restart"])
        self.assertEqual(self.s.view()["revision"],self.s.view()["active_revision"])
        self.assertFalse(self.s.apply_path.exists())

    def test_manifest_defaults_seed_and_full_url(self):
        v=self.s.view()
        self.assertEqual(v["addon_manifest"],"http://127.0.0.1:18123/manifest.json")
        self.assertFalse(v["manifest_configured"])
        self.s.seed_manifest("https://example.invalid:18453/manifest.json")
        self.assertTrue(self.s.view()["manifest_configured"])
        self.assertEqual(self.s.view()["addon_manifest"],"https://example.invalid:18453/manifest.json")
        v=self.change("manifest",url="https://another.invalid/manifest.json")
        self.assertEqual(v["addon_manifest"],"https://another.invalid/manifest.json")
        with self.assertRaises(sc.ConfigError):
            self.change("manifest",url="http://127.0.0.1:18124/ui/")
        self.assertFalse(self.s.view()["pending_restart"])
