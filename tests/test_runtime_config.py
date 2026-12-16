import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import runtime_config as c

ENV={"EPISODE_RATINGS_ENABLED":"1","PROVIDER_RATINGS_ENABLED":"1",
     "TRAKT_CLIENT_ID":"private-trakt-key","TMDB_API_KEY":"private.tmdb.token"}

class RuntimeConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.store=c.Store(self.root,ENV)
    def change(self,values):
        return self.store.change({"action":"save","revision":self.store.view()["revision"],"values":values})
    def test_bootstrap_and_mask(self):
        s=self.store
        self.assertTrue(s.view()["env_synced"])
        self.assertTrue(s.view()["active"]["TRAKT_CLIENT_ID_CONFIGURED"])
        for key in ENV["TRAKT_CLIENT_ID"],ENV["TMDB_API_KEY"]:
            self.assertNotIn(key,json.dumps(s.view()))
        for p in s.path,s.env_path:
            self.assertEqual(p.stat().st_mode & 0o777,0o600)
        self.assertIn("TRAKT_CLIENT_ID='private-trakt-key'",s.env_path.read_text())
        self.assertEqual(c.Store(self.root,{}).startup_values(),s.startup_values())
    def test_draft_does_not_activate_until_approved(self):
        v=self.change({"CACHE_ITEMS":64})
        self.assertTrue(v["pending_restart"])
        self.assertEqual(c.Store(self.root,{}).startup_values()["CACHE_ITEMS"],128)
        with self.store.prepare_apply(v["revision"]): pass
        next=c.Store(self.root,{})
        self.assertEqual(next.startup_values()["CACHE_ITEMS"],64)
        self.assertEqual(next.view()["active"]["CACHE_ITEMS"],128)
        next.commit_startup()
        self.assertFalse(next.view()["pending_restart"])
        self.assertIn("CACHE_ITEMS='64'",next.env_path.read_text())
        self.assertEqual(c.Store(self.root,{}).startup_values()["CACHE_ITEMS"],64)
    def test_interrupted_activation_reverts_on_restart(self):
        v=self.change({"CACHE_ITEMS":64})
        with self.store.prepare_apply(v["revision"]): pass
        attempted=c.Store(self.root,{})
        self.assertEqual(attempted.startup_values()["CACHE_ITEMS"],64)
        recovered=c.Store(self.root,{})
        self.assertEqual(recovered.startup_values()["CACHE_ITEMS"],128)
        self.assertTrue(recovered.view()["activation_error"])
        self.assertTrue(recovered.view()["pending_restart"])
    def test_invalid_and_stale_requests(self):
        for values in ({"TRAKT_CLIENT_ID":""},{"CACHE_ITEMS":9999},
                       {"EPISODE_RATINGS_MIN_VOTES":19},{"EPISODE_RATINGS_ENABLED":False},
                       {"LISTEN_PORT":42},{"TMDB_API_KEY":"bad\nkey"}):
            with self.assertRaises(c.Error): self.change(values)
        with self.assertRaises(c.Error):
            self.store.change({"action":"save","revision":"stale","values":{"CACHE_ITEMS":64}})
        self.assertFalse(self.store.view()["pending_restart"])
    def test_credentials_validated_and_never_returned(self):
        with patch.object(c,"probe") as p:
            v=self.change({"TRAKT_CLIENT_ID":"new-key"})
            p.assert_called_once_with("trakt","new-key")
        self.assertNotIn("new-key",json.dumps(v))
        self.assertIn("private-trakt-key",self.store.env_path.read_text())
        with patch.object(c,"probe",side_effect=c.Error("failed")):
            with self.assertRaises(c.Error): self.change({"TMDB_API_KEY":"bad-key"})
        self.assertEqual(self.store.view()["revision"],v["revision"])
    def test_generated_env_repairs_and_does_not_import_external_edits(self):
        self.store.env_path.write_text("CACHE_ITEMS='32'\n")
        self.assertFalse(self.store.view()["env_synced"])
        s=c.Store(self.root,{"CACHE_ITEMS":"32"})
        self.assertEqual(s.startup_values()["CACHE_ITEMS"],128)
        self.assertTrue(s.view()["env_synced"])
    def test_scheduler_contention(self):
        import fcntl
        v=self.change({"CACHE_ITEMS":64})
        with (self.root/".scheduler.lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaises(c.Error): self.store.prepare_apply(v["revision"])
        self.assertFalse(self.store.applying)

if __name__=="__main__": unittest.main()
