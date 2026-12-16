import copy
import datetime as dt
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import episode_ratings as er
import imdb_index_builder as builder

PARENT = "tt0903747"
EP = "tt0959621"
TODAY = dt.date(2026, 12, 16)


def source(name):
    return iter({
        "title.ratings": [
            {"tconst": EP, "averageRating": "9.1", "numVotes": "88702"},
            {"tconst": "tt1234568", "averageRating": "8.3", "numVotes": "19"},
            {"tconst": "tt1234569", "averageRating": "8.4", "numVotes": "500"},
        ],
        "title.episode": [
            {"tconst": EP, "parentTconst": PARENT, "seasonNumber": "1", "episodeNumber": "1"},
            {"tconst": "tt1234568", "parentTconst": PARENT, "seasonNumber": "1", "episodeNumber": "2"},
            {"tconst": "tt1234569", "parentTconst": PARENT, "seasonNumber": "1", "episodeNumber": "3"},
            {"tconst": "tt1234570", "parentTconst": PARENT, "seasonNumber": "1", "episodeNumber": "3"},
        ],
        "title.basics": [
            {"tconst": ident, "titleType": "tvEpisode", "primaryTitle": title, "originalTitle": title, "startYear": "2008"}
            for ident, title in [(EP, "Pilot"), ("tt1234568", "Second"), ("tt1234569", "Third")]
        ],
    }[name])


class RatingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "index.sqlite"
        builder.build_db(self.path, source=source, min_rows=1, canaries=((PARENT, EP),))

    def video(self, **kw):
        return dict({"id": PARENT + ":1:1", "title": "Pilot", "season": 1,
                     "episode": 1, "released": "2008-01-20T00:00:00Z", "available": True}, **kw)

    def check(self, videos, parent=PARENT, path=None):
        meta = {"id": parent, "videos": videos}
        before = copy.deepcopy(meta)
        stats = er.enrich(meta, parent, path or self.path, today=TODAY)
        # Every other field and the order/length must remain byte-for-byte equivalent.
        cleaned = copy.deepcopy(meta)
        for old, new in zip(before["videos"], cleaned["videos"]):
            if "rating" not in old:
                new.pop("rating", None)
            else:
                new["rating"] = old["rating"]
        self.assertEqual(before, cleaned)
        return stats

    def test_index(self):
        self.assertEqual(er.status(self.path)["episode_rows"], 4)

    def test_title_year(self):
        v = self.video()
        self.assertEqual(self.check([v])["added"], 1)
        self.assertEqual(v["rating"], 9.1)

    def test_exact_episode_id(self):
        v = self.video(title="Localized title", ids={"imdb": EP})
        self.assertEqual(self.check([v])["added"], 1)

    def test_native_rating(self):
        v = self.video(rating=7.6)
        self.assertEqual(self.check([v])["native"], 1)
        self.assertEqual(v["rating"], 7.6)

    def test_wrong_title(self):
        v = self.video(title="Another episode")
        self.assertEqual(self.check([v])["unverified_title_year"], 1)
        self.assertNotIn("rating", v)

    def test_generic_title(self):
        self.assertFalse(er.title_key("Episode 1"))

    def test_wrong_year(self):
        self.assertEqual(self.check([self.video(released="2009-01-20")])["year_conflict"], 1)

    def test_wrong_id(self):
        self.assertEqual(self.check([self.video(ids={"imdb": "tt9999999"})])["id_conflict"], 1)

    def test_wrong_composite_parent(self):
        self.assertEqual(self.check([self.video(id="tt9999999:1:1")])["id_conflict"], 1)

    def test_duplicate_bridge_pair(self):
        self.assertEqual(self.check([self.video(), self.video()])["invalid_or_duplicate_pair"], 2)

    def test_duplicate_unrated_imdb_pair(self):
        v = self.video(id=PARENT+":1:3", episode=3, title="Third")
        self.assertEqual(self.check([v])["missing_or_ambiguous_pair"], 1)

    def test_min_votes(self):
        v = self.video(id=PARENT+":1:2", episode=2, title="Second")
        self.assertEqual(self.check([v])["no_qualified_rating"], 1)

    def test_unreleased(self):
        self.assertEqual(self.check([self.video(released="2027-01-01")])["unreleased"], 1)

    def test_special(self):
        self.assertEqual(self.check([self.video(season=0)])["invalid_or_duplicate_pair"], 1)

    def test_missing_index(self):
        self.assertEqual(self.check([self.video()], path=self.path.with_name("absent.sqlite"))["index_unavailable"], 1)

    def test_failed_refresh_preserves_index(self):
        original = self.path.read_bytes()
        with patch.object(builder, "MIN_FREE", 0), patch.object(builder, "build_db", side_effect=RuntimeError("failure")):
            with self.assertRaises(RuntimeError):
                builder.refresh(self.path)
        self.assertEqual(original, self.path.read_bytes())

    def test_invalid_ratings(self):
        for value in [None, True, "nan", "inf", -1, 0, 11, {}]:
            self.assertFalse(er.valid_rating(value))

    def test_title_normalization_ampersand_and_spelling(self):
        self.assertEqual(er.title_key("Lost & Found"), er.title_key("Lost and Found"))
        self.assertEqual(er.title_key("Judgement Day"), er.title_key("Judgment Day"))
        self.assertNotEqual(er.title_key("Lost Found"), er.title_key("Lost and Found"))

    def test_verified_sopranos_alias_is_scoped_to_exact_identity(self):
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO episodes VALUES (?,?,?,?,?,?,?,?,?)",
                       ("tt0705282","tt0141842",1,1,"Pilot","Pilot",1999,8.4,19623))
            db.execute("INSERT INTO episodes VALUES (?,?,?,?,?,?,?,?,?)",
                       ("tt0000001","tt0000002",1,1,"Pilot","Pilot",1999,8.4,19623))
        v = self.video(id="tt0141842:1:1", title="The Sopranos", released="1999-01-10")
        self.assertEqual(self.check([v], parent="tt0141842")["added"], 1)
        v = self.video(id="tt0000002:1:1", title="The Sopranos", released="1999-01-10")
        self.assertEqual(self.check([v], parent="tt0000002")["unverified_title_year"], 1)
        v = self.video(id="tt0141842:1:1", title="The Sopranos", released="2000-01-10")
        self.assertEqual(self.check([v], parent="tt0141842")["year_conflict"], 1)
