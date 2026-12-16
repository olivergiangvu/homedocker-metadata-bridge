import fcntl
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import runtime_config as rc
import source_config as sc

class RuntimeConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.env={"EPISODE_RATINGS_ENABLED":"1","PROVIDER_RATINGS_ENABLED":"1",
                  "TRAKT_CLIENT_ID":"private-trakt-key","TMDB_API_KEY":"private-tmdb-token"}
        self.store=rc.Store(self.root,self.env)

    def apply(self,settings,revision=None):
        return self.store.prepare_apply({"action":"apply","revision":revision or self.store.view()["revision"],"settings":settings})

    def test_seed_once_and_redact(self):
        self.assertEqual(self.store.path.stat().st_mode & 0o777,0o600)
        self.assertEqual(rc.decode(self.store.path.read_bytes()),self.store.active)
        self.assertNotIn("private-trakt-key",json.dumps(self.store.view()))
        self.assertNotIn("private-tmdb-token",json.dumps(self.store.view()))
        self.assertTrue(self.store.view()["credentials"]["TRAKT_CLIENT_ID"])
        self.assertEqual(rc.Store(self.root,{}).active,self.store.active)

    def test_apply_survives_restart_and_ignores_stale_bootstrap(self):
        old=self.store.view()["revision"]
        with patch.object(rc,"probe") as probe:
            lock,expected=self.apply({"TRAKT_CLIENT_ID":"replacement-key","SEARCH_TTL_SECONDS":"600"})
            lock.close()
            probe.assert_called_once_with("TRAKT_CLIENT_ID","replacement-key")
        self.assertTrue(self.store.view()["applying"])
        self.assertEqual(self.store.view()["revision"],old)
        new=rc.Store(self.root,self.env)
        self.assertEqual(new.view()["revision"],expected)
        self.assertEqual(new.active["TRAKT_CLIENT_ID"],"replacement-key")
        self.assertEqual(new.active["SEARCH_TTL_SECONDS"],"600")
        self.assertFalse(new.view()["applying"])

    def test_failed_validation_keeps_file(self):
        original=self.store.path.read_bytes()
        with patch.object(rc,"probe",side_effect=sc.ConfigError("Credential validation failed")):
            with self.assertRaises(sc.ConfigError): self.apply({"TMDB_API_KEY":"wrong"})
        self.assertEqual(original,self.store.path.read_bytes())
        self.assertFalse(self.store.applying)
        for settings in ({"LISTEN_PORT":"9999"},{"CACHE_ITEMS":"900"},
                         {"TRAKT_CLIENT_ID":""},{"TMDB_API_KEY":"bad\nINJECT=1"},
                         {"EPISODE_RATINGS_ENABLED":"0"}):
            with self.assertRaises(sc.ConfigError): self.apply(settings)
            self.assertEqual(original,self.store.path.read_bytes())

    def test_revision_and_scheduler_lock(self):
        with self.assertRaises(sc.ConfigError): self.apply({"SEARCH_TTL_SECONDS":"600"},"stale")
        with (self.root/".scheduler.lock").open("a") as locked:
            fcntl.flock(locked,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaises(sc.ConfigError): self.apply({"SEARCH_TTL_SECONDS":"600"})
        self.assertEqual(self.store.active,rc.decode(self.store.path.read_bytes()))

    def test_explicit_disable_and_clear(self):
        with patch.object(rc,"probe") as probe:
            lock,_=self.apply({"PROVIDER_RATINGS_ENABLED":"0","TRAKT_CLIENT_ID":"","TMDB_API_KEY":""})
            lock.close()
            probe.assert_not_called()
        new=rc.Store(self.root,self.env)
        self.assertFalse(new.view()["credentials"]["TRAKT_CLIENT_ID"])
        self.assertEqual(new.active["PROVIDER_RATINGS_ENABLED"],"0")

    def test_private_permissions_and_duplicate_keys(self):
        self.store.path.chmod(0o644)
        with self.assertRaises(sc.ConfigError): rc.Store(self.root,self.env)
        with self.assertRaises(sc.ConfigError): rc.decode(rc.encode(self.store.active)+b"TRAKT_CLIENT_ID='duplicate'\n")

    def test_out_of_band_file_edit_rejected(self):
        changed={**self.store.active,"SEARCH_TTL_SECONDS":"900"}
        sc.atomic(self.store.path,rc.encode(changed))
        with self.assertRaises(sc.ConfigError): self.apply({"SEARCH_TTL_SECONDS":"600"})
        self.assertEqual(rc.decode(self.store.path.read_bytes()),changed)
