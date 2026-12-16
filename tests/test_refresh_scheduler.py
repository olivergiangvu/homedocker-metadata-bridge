import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import subprocess

import refresh_scheduler as s


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "imdb-ratings.sqlite"
        self.state = self.db.parent / "refresh-state.json"
        self.now = int(dt.datetime(2026, 12, 16, 12, tzinfo=s.LOCAL).timestamp())

    def tick(self, runner, force=False):
        return s.tick(self.db, force=force, clock=lambda: self.now, runner=runner)

    def test_weekly_slot(self):
        monday = dt.datetime(2026, 12, 14, 4, 20, tzinfo=s.LOCAL)
        self.assertEqual(s.weekly_slot(monday.timestamp()), int(monday.timestamp()))
        self.assertEqual(s.weekly_slot(monday.timestamp()-1), int((monday-dt.timedelta(days=7)).timestamp()))

    def test_existing_fresh_snapshot_does_not_rebuild(self):
        self.db.touch()
        with patch.object(s, "snapshot_fresh", return_value=True):
            self.assertEqual(self.tick(lambda _: self.fail("unexpected build")), "success")
        self.assertEqual(s.read_state(self.state)["attempts"], 0)

    def test_retry_persists_and_stops_after_three_attempts(self):
        calls = []
        def fail(db):
            calls.append(db)
            return False
        self.assertEqual(self.tick(fail), "retry")
        self.assertEqual(self.tick(fail), "retry")
        self.assertEqual(len(calls), 1)
        self.now += 1800
        self.assertEqual(self.tick(fail), "retry")
        self.now += 1800
        self.assertEqual(self.tick(fail), "exhausted")
        self.now += 1800
        self.assertEqual(self.tick(fail), "exhausted")
        self.assertEqual(len(calls), 3)
        self.assertEqual(s.read_state(self.state)["attempts"], 3)

    def test_success_stops_retry(self):
        self.assertEqual(self.tick(lambda _: False), "retry")
        self.now += 1800
        self.assertEqual(self.tick(lambda db: db.touch() or True), "success")
        self.now += 1800
        self.assertEqual(self.tick(lambda _: self.fail("unexpected retry")), "success")

    def test_restart_after_interrupted_attempt(self):
        s.save_state(self.state, {"slot":s.weekly_slot(self.now),"attempts":1,"phase":"running","next_at":self.now})
        self.assertEqual(self.tick(lambda _: self.fail("retry not yet due")), "retry")
        self.now += 1800
        self.assertEqual(self.tick(lambda _: True), "success")
        self.assertEqual(s.read_state(self.state)["attempts"], 2)

    def test_new_week_catches_up_after_exhaustion(self):
        s.save_state(self.state, {"slot":s.weekly_slot(self.now),"attempts":3,"phase":"exhausted","next_at":self.now})
        self.now += 8*86400
        self.assertEqual(self.tick(lambda _: True), "success")
        self.assertEqual(s.read_state(self.state)["attempts"], 1)

    def test_manual_run_uses_same_lock_and_state(self):
        with s.scheduler_lock(self.db.parent) as locked:
            self.assertTrue(locked)
            self.assertEqual(self.tick(lambda _: self.fail("duplicate build"), force=True), "busy")
        self.assertEqual(self.tick(lambda _: True, force=True), "success")

    def test_timeout_retries_without_modifying_snapshot(self):
        self.db.write_bytes(b"existing")
        def timeout(_):
            raise subprocess.TimeoutExpired("builder", 10800)
        self.assertEqual(self.tick(timeout, force=True), "retry")
        self.assertEqual(self.db.read_bytes(), b"existing")

    def test_invalid_state_fails_closed(self):
        self.state.write_text("{}")
        with self.assertRaises(ValueError):
            self.tick(lambda _: self.fail("invalid state must not launch job"))

    def test_image_packaging_and_no_host_scheduler(self):
        root = Path(__file__).resolve().parents[1]
        dockerfile = (root / "Dockerfile").read_text()
        compose = (root / "compose.yml").read_text()
        self.assertIn("refresh_scheduler.py", dockerfile)
        self.assertIn("USER 65534:65534", dockerfile)
        self.assertIn("./ratings-data:/data:rw", compose)
        self.assertNotIn("./bridge.py:/app/bridge.py", compose)
        self.assertNotIn("cpus:", compose)
        self.assertNotIn("mem_limit:", compose)
        self.assertIn("SQLITE_TMPDIR", compose)

    def test_missing_snapshot_after_success_bootstraps(self):
        s.save_state(self.state, {"slot":s.weekly_slot(self.now),"attempts":1,"phase":"success","next_at":self.now})
        self.assertEqual(self.tick(lambda db: db.touch() or True), "success")
        self.assertTrue(self.db.is_file())
