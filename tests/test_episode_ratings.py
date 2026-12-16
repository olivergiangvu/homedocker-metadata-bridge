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
            {"tconst": "tt1234571", "parentTconst": PARENT, "seasonNumber": "1", "episodeNumber": "4"},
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
        # Only rating and its provenance may change; everything else stays intact.
        cleaned = copy.deepcopy(meta)
        for old, new in zip(before["videos"], cleaned["videos"]):
            if "rating" not in old:
                new.pop("rating", None)
            else:
                new["rating"] = old["rating"]
            if "ratingSource" not in old:
                new.pop("ratingSource", None)
            else:
                new["ratingSource"] = old["ratingSource"]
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

    def test_imdb_attribution_for_added_rating_only(self):
        v = self.video(ratings=[{"value":"TV-MA","system":"US"}])
        self.assertEqual(self.check([v])["added"], 1)
        self.assertEqual(v["rating"], 9.1)
        self.assertEqual(v["ratingSource"], "imdb")
        self.assertEqual(v["ratings"], [{"value":"TV-MA","system":"US"}])

    def test_native_rating_unknown_source_stays_unknown(self):
        v = self.video(rating=8.1)
        self.check([v])
        self.assertNotIn("ratingSource", v)

    def test_native_rating_known_source_preserved(self):
        v = self.video(rating=8.1, ratingSource="tmdb")
        self.check([v])
        self.assertEqual(v["ratingSource"], "tmdb")
        self.assertEqual(v["rating"], 8.1)

    def test_rejected_episode_never_attributed(self):
        v = self.video(title="Wrong title")
        self.check([v])
        self.assertNotIn("ratingSource", v)

    def test_replaced_invalid_rating_gets_actual_source(self):
        v = self.video(rating=0, ratingSource="tmdb")
        self.assertEqual(self.check([v])["added"], 1)
        self.assertEqual(v["ratingSource"], "imdb")
        self.assertEqual(v["rating"], 9.1)

    def test_unavailable_index_never_adds_provenance(self):
        v = self.video()
        self.check([v], path=self.path.with_name("absent.sqlite"))
        self.assertNotIn("ratingSource", v)

    def test_compact_builder_retains_rated_and_ambiguity_siblings_only(self):
        with sqlite3.connect(self.path) as db:
            ids = {r[0] for r in db.execute("SELECT episode_id FROM episodes")}
        self.assertEqual(ids, {EP,"tt1234568","tt1234569","tt1234570"})
        status = er.status(self.path)
        self.assertEqual(status["mapping_rows"], 5)
        self.assertEqual(status["episode_rows"], 4)
        self.assertEqual(status["rated_rows"], 3)
        self.assertEqual(status["layout"], builder.LAYOUT)

    def test_compact_existing_preserves_ratings_and_original_age(self):
        # Convert fixture to the old full layout and add an unrelated unrated row.
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO episodes(episode_id,parent_id,season,episode) VALUES (?,?,?,?)",
                       ("tt1234571", PARENT, 1, 4))
            db.execute("UPDATE index_info SET value='5' WHERE key='episode_rows'")
            db.execute("DELETE FROM index_info WHERE key IN ('layout','mapping_rows')")
        before = er.status(self.path)
        target = self.path.with_name("compact.sqlite")
        builder.compact_db(self.path, target)
        after = er.status(target)
        self.assertEqual(after["built_at"], before["built_at"])
        self.assertEqual(after["mapping_rows"], 5)
        self.assertEqual(after["episode_rows"], 4)
        self.assertEqual(after["rated_rows"], before["rated_rows"])
        self.assertEqual(after["layout"], builder.LAYOUT)
        v = self.video()
        self.assertEqual(self.check([v], path=target)["added"], 1)
        v = self.video(id=PARENT+":1:3", episode=3, title="Third")
        self.assertEqual(self.check([v], path=target)["missing_or_ambiguous_pair"], 1)
        v = self.video(id=PARENT+":1:2", episode=2, title="Second")
        self.assertEqual(er.enrich({"videos":[v]}, PARENT, target, min_votes=1, today=TODAY)["added"], 1)

    def test_compact_refresh_is_idempotent(self):
        before = self.path.read_bytes()
        with patch.object(builder, "compact_db") as mock:
            builder.refresh(self.path, compact_only=True)
            mock.assert_not_called()
        self.assertEqual(before, self.path.read_bytes())

    def test_compaction_failure_preserves_live_snapshot(self):
        with sqlite3.connect(self.path) as db:
            db.execute("DELETE FROM index_info WHERE key='layout'")
        before = self.path.read_bytes()
        with patch.object(builder, "COMPACT_MIN_FREE", 0), patch.object(builder, "compact_db", side_effect=RuntimeError("failure")):
            with self.assertRaises(RuntimeError):
                builder.refresh(self.path, compact_only=True)
        self.assertEqual(before, self.path.read_bytes())

    def test_refresh_lock_contention_is_retryable_and_preserves_snapshot(self):
        import fcntl
        original = self.path.read_bytes()
        with open(self.path.parent / ".refresh.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(RuntimeError, "retry later"):
                builder.refresh(self.path)
        self.assertEqual(original, self.path.read_bytes())


    def test_candidate_filter_has_no_false_negatives(self):
        filt = builder.CandidateFilter(12)
        keys = ["tt%07d" % i for i in range(2000)] + [(PARENT, 1, i) for i in range(2000)]
        for key in keys:
            filt.add(key)
        self.assertTrue(all(key in filt for key in keys))

    def test_all_false_positives_still_require_exact_sql(self):
        target = self.path.with_name("all-candidates.sqlite")
        with patch.object(builder.CandidateFilter, "__contains__", return_value=True):
            builder.build_db(target, source=source, min_rows=1, canaries=((PARENT, EP),))
        with sqlite3.connect(self.path) as old, sqlite3.connect(target) as new:
            sql = "SELECT * FROM episodes ORDER BY episode_id"
            self.assertEqual(old.execute(sql).fetchall(), new.execute(sql).fetchall())

    def test_unrated_sibling_before_rated_mapping_is_retained(self):
        def reversed_source(name):
            rows = list(source(name))
            return iter(reversed(rows)) if name == "title.episode" else iter(rows)
        target = self.path.with_name("reversed.sqlite")
        builder.build_db(target, source=reversed_source, min_rows=1, canaries=((PARENT, EP),))
        with sqlite3.connect(self.path) as old, sqlite3.connect(target) as new:
            sql = "SELECT * FROM episodes ORDER BY episode_id"
            self.assertEqual(old.execute(sql).fetchall(), new.execute(sql).fetchall())

    def test_episode_spool_replays_identical_gzip_without_redownload(self):
        import gzip
        import io
        raw = b"tconst\tparentTconst\tseasonNumber\tepisodeNumber\n"
        raw += b"tt0959621\ttt0903747\t1\t1\n"
        with patch.object(builder, "open_dataset", return_value=io.BytesIO(gzip.compress(raw))) as download:
            with builder.episode_passes(builder.tsv, self.path.parent) as replay:
                first, second = list(replay()), list(replay())
            self.assertEqual(first, second)
            self.assertEqual(first[0]["tconst"], EP)
            download.assert_called_once_with("title.episode")

    def test_new_ratings_and_mapping_changes_are_not_frozen(self):
        def changed_source(name):
            rows = list(source(name))
            if name == "title.ratings":
                rows[0]["averageRating"] = "9.2"
                rows.append({"tconst":"tt1234571","averageRating":"8.8","numVotes":"100"})
            if name == "title.basics":
                rows.append({"tconst":"tt1234571","titleType":"tvEpisode","primaryTitle":"Fourth",
                             "originalTitle":"Fourth","startYear":"2008"})
            return iter(rows)
        target = self.path.with_name("changed.sqlite")
        builder.build_db(target, source=changed_source, min_rows=1, canaries=((PARENT, EP),))
        with sqlite3.connect(target) as db:
            self.assertEqual(db.execute("SELECT rating FROM episodes WHERE episode_id=?", (EP,)).fetchone(), (9.2,))
            self.assertEqual(db.execute("SELECT rating,title FROM episodes WHERE episode_id='tt1234571'").fetchone(), (8.8,"Fourth"))

    def native_fixture(self, target, modify=None):
        import csv
        import gzip
        import io
        import os
        binary = os.getenv("IMDB_NATIVE_TEST_BINARY")
        if not binary:
            self.skipTest("compiled native test binary not provided")
        def opener(name):
            rows = list(source(name))
            if modify:
                rows = modify(name, rows)
            fields = list(rows[0])
            out = io.StringIO(newline="")
            writer = csv.DictWriter(out, fieldnames=fields, delimiter="\t",
                                    quoting=csv.QUOTE_NONE, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
            return io.BytesIO(gzip.compress(out.getvalue().encode("utf-8")))
        return builder.build_native_db(target, opener=opener, binary=binary,
                                       min_rows=1, canaries=((PARENT, EP),))

    def test_native_full_row_parity_with_python(self):
        target = self.path.with_name("native.sqlite")
        self.assertEqual(self.native_fixture(target), (5,3,3))
        with sqlite3.connect(self.path) as old, sqlite3.connect(target) as new:
            self.assertEqual(old.execute("SELECT * FROM episodes ORDER BY episode_id").fetchall(),
                             new.execute("SELECT * FROM episodes ORDER BY episode_id").fetchall())
            self.assertEqual(new.execute("PRAGMA quick_check").fetchone(), ("ok",))
            self.assertEqual(new.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall(),
                             [("episodes",),("index_info",)])

    def test_native_reversed_order_unicode_and_new_ratings(self):
        def modify(name, rows):
            if name == "title.ratings":
                rows.append({"tconst":"tt1234571","averageRating":"8.8","numVotes":"100"})
            if name == "title.basics":
                rows.append({"tconst":"tt1234571","titleType":"tvEpisode","primaryTitle":"第四集 – Épisode",
                             "originalTitle":"\u7b2c\u56db\u96c6","startYear":"2008"})
            if name == "title.episode":
                rows.reverse()
            return rows
        target = self.path.with_name("native-reversed.sqlite")
        expected = self.path.with_name("python-reversed.sqlite")
        self.native_fixture(target, modify)
        builder.build_db(expected, source=lambda n:iter(modify(n,list(source(n)))),
                         min_rows=1, canaries=((PARENT,EP),))
        with sqlite3.connect(expected) as old, sqlite3.connect(target) as new:
            sql = "SELECT * FROM episodes ORDER BY episode_id"
            self.assertEqual(old.execute(sql).fetchall(), new.execute(sql).fetchall())

    def test_native_corrupt_gzip_fails(self):
        import gzip
        import io
        import os
        import subprocess
        binary = os.getenv("IMDB_NATIVE_TEST_BINARY")
        if not binary:
            self.skipTest("compiled native test binary not provided")
        target = self.path.with_name("native-corrupt.sqlite")
        with sqlite3.connect(target) as db:
            db.executescript(builder.SCHEMA + builder.RAW_RATINGS_SCHEMA.replace("TEMP TABLE","TABLE"))
        raw = gzip.compress(b"tconst\taverageRating\tnumVotes\ntt0959621\t9.1\t88702\n")
        with self.assertRaises((RuntimeError, subprocess.CalledProcessError, BrokenPipeError)):
            builder.native_phase(target, "ratings", io.BytesIO(raw[:-6]), binary)


class DoctorXGenericRatingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "index.sqlite"
        self.sid = "tt39328047"
        self.rows = [
            ("tt39378379","10-09",8.1,316), ("tt45597123","10-10",8.3,277),
            ("tt45597125","10-16",8.1,228), ("tt45597126","10-17",8.0,227),
            ("tt45597128","10-23",8.5,221), ("tt45597130","10-24",7.5,219),
            ("tt45597132","10-30",7.2,176), ("tt45597134","10-31",7.6,159),
            ("tt45597137","11-06",8.4,154), ("tt45597138","11-07",8.8,166),
            ("tt45597143","11-13",7.9,139), ("tt45597147","11-14",6.5,122),
        ]
        with sqlite3.connect(self.path) as db:
            db.execute("PRAGMA user_version=1")
            db.execute("CREATE TABLE episodes (episode_id TEXT PRIMARY KEY,parent_id TEXT,season INTEGER,episode INTEGER,title TEXT,original_title TEXT,year INTEGER,rating REAL,votes INTEGER)")
            for i,(eid,day,rating,votes) in enumerate(self.rows,1):
                db.execute("INSERT INTO episodes VALUES (?,?,?,?,?,?,?,?,?)",
                           (eid,self.sid,1,i,f"Episode #1.{i}",f"Episode #1.{i}",2026,rating,votes))

    def video(self,i=5,**kw):
        return dict({"id":f"{self.sid}:1:{i}","season":1,"episode":i,
                     "title":f"Episode {i}","released":"2026-"+self.rows[i-1][1]+"T11:00:00Z"},**kw)

    def enrich(self,vs, sid=None):
        return er.enrich({"videos":vs},sid or self.sid,self.path,today=TODAY)

    def test_all_twelve_and_only_rating_fields_change(self):
        vs=[self.video(i) for i in range(1,13)]
        before=copy.deepcopy(vs)
        self.assertEqual(self.enrich(vs)["added"],12)
        for v,original,row in zip(vs,before,self.rows):
            self.assertEqual(v.pop("rating"),row[2])
            self.assertEqual(v.pop("ratingSource"),"imdb")
            self.assertEqual(v,original)

    def test_generic_mismatch_rejected(self):
        for kw in ({"title":"Episode 6"},{"released":"2026-10-24"},
                   {"id":"unverified"},{"id":"tt39328047:1:6"},
                   {"ids":{"imdb":"tt9999999"}},{"available":False},
                   {"released":"2027-10-23"}):
            with self.subTest(kw=kw):
                v=self.video(**kw)
                self.assertEqual(self.enrich([v])["added"],0)
                self.assertNotIn("rating",v)

    def test_unreviewed_series_generic_slot_supported(self):
        other="tt9999999"
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO episodes VALUES (?,?,?,?,?,?,?,?,?)",
                       ("tt9999998",other,1,5,"Episode #1.5","Episode #1.5",2026,8.5,221))
        v = self.video(id=other+":1:5")
        self.assertEqual(self.enrich([v],other)["added"],1)
        self.assertEqual((v["rating"],v["ratingSource"]),(8.5,"imdb"))

    def test_database_identity_change_rejected(self):
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE episodes SET episode_id='tt9999998' WHERE episode=5")
        self.assertEqual(self.enrich([self.video()])["unverified_title_year"],1)

    def test_ambiguous_pair_rejected(self):
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO episodes VALUES (?,?,?,?,?,?,?,?,?)",
                       ("tt9999998",self.sid,1,5,"Episode #1.5",None,2026,None,None))
        self.assertEqual(self.enrich([self.video()])["missing_or_ambiguous_pair"],1)

    def test_votes_and_native_rating_preserved(self):
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE episodes SET votes=19 WHERE episode=5")
        self.assertEqual(self.enrich([self.video()])["no_qualified_rating"],1)
        v=self.video(rating=7.2,ratingSource="tmdb")
        self.assertEqual(self.enrich([v])["native"],1)
        self.assertEqual((v["rating"],v["ratingSource"]),(7.2,"tmdb"))

    def test_scores_remain_dynamic(self):
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE episodes SET rating=8.9 WHERE episode=5")
        v=self.video()
        self.assertEqual(self.enrich([v])["added"],1)
        self.assertEqual(v["rating"],8.9)


class UniversalGenericRatingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "index.sqlite"
        self.sid = "tt9876543"
        with sqlite3.connect(self.path) as db:
            db.execute("PRAGMA user_version=1")
            db.execute("CREATE TABLE episodes (episode_id TEXT PRIMARY KEY,parent_id TEXT,season INTEGER,episode INTEGER,title TEXT,original_title TEXT,year INTEGER,rating REAL,votes INTEGER)")
            db.execute("INSERT INTO episodes VALUES (?,?,?,?,?,?,?,?,?)",
                       ("tt9876544",self.sid,2,3,"Episode #2.3","Episode #2.3",2025,8.7,42))

    def video(self, **kw):
        return dict({"id":self.sid+":2:3","season":2,"episode":3,
                     "title":"Episode 3","released":"2025-01-03"}, **kw)

    def enrich(self, *videos, **kwargs):
        return er.enrich({"videos":list(videos)},self.sid,self.path,today=TODAY,**kwargs)

    def test_generic_formats(self):
        for title in ("Episode 03","Ep. 3","Episode #2.3","S02E03",
                      "Part 3","Chapter 3","Folge 3","Épisode 3","Episodio 3",
                      "Episódio 3","Tập 3","第3集","第３話","제3화","Серия 3"):
            with self.subTest(title=title):
                v=self.video(title=title)
                before=copy.deepcopy(v)
                self.assertEqual(self.enrich(v)["added"],1)
                self.assertEqual(v.pop("rating"),8.7)
                self.assertEqual(v.pop("ratingSource"),"imdb")
                self.assertEqual(v,before)

    def test_generic_conflicts(self):
        for kw in ({"title":"Episode 4"},{"title":"S01E03"},{"title":"Episode #2.4"},
                   {"title":"Episode 3: Finale"},{"title":"Unknown"},{"title":""},
                   {"id":"opaque:2:3"},{"id":"tt9999999:2:3"},{"id":self.sid+":1:3"},
                   {"released":"2024-01-03"},{"released":"2027-01-03"},{"released":""},
                   {"available":False},{"ids":{"imdb":"tt9999999"}}):
            with self.subTest(kw=kw):
                v=self.video(**kw)
                self.assertEqual(self.enrich(v)["added"],0)
                self.assertNotIn("rating",v)

    def test_descriptive_imdb_title_needs_identity_evidence(self):
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE episodes SET title='The Finale',original_title='The Finale'")
        v=self.video()
        self.assertEqual(self.enrich(v)["added"],0)
        v=self.video(ids={"imdb":"tt9876544"})
        self.assertEqual(self.enrich(v)["added"],1)

    def test_conflicting_imdb_generic_alias(self):
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE episodes SET original_title='S01E03'")
        self.assertEqual(self.enrich(self.video())["added"],0)

    def test_same_wrong_generic_title_not_normal_title_match(self):
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE episodes SET title='S01E03',original_title='S01E03'")
        self.assertEqual(self.enrich(self.video(title="S01E03"))["added"],0)

    def test_ambiguous_imdb_slot(self):
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO episodes VALUES (?,?,?,?,?,?,?,?,?)",
                       ("tt9876545",self.sid,2,3,"Episode #2.3",None,2025,None,None))
        self.assertEqual(self.enrich(self.video())["missing_or_ambiguous_pair"],1)

    def test_duplicate_provider_slot(self):
        self.assertEqual(self.enrich(self.video(),self.video())["invalid_or_duplicate_pair"],2)

    def test_native_and_min_votes(self):
        v=self.video(rating=7.3,ratingSource="tmdb")
        self.assertEqual(self.enrich(v)["native"],1)
        self.assertEqual((v["rating"],v["ratingSource"]),(7.3,"tmdb"))
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE episodes SET votes=1")
        self.assertEqual(self.enrich(self.video())["no_qualified_rating"],1)
        self.assertEqual(self.enrich(self.video(),min_votes=1)["added"],1)

    def test_missing_imdb_year(self):
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE episodes SET year=NULL")
        self.assertEqual(self.enrich(self.video())["added"],0)


class AnimeLocalizedRatingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "anime.sqlite"
        self.sid = "tt43691353"
        with sqlite3.connect(self.path) as db:
            db.execute("PRAGMA user_version=1")
            db.execute("CREATE TABLE episodes (episode_id TEXT PRIMARY KEY,parent_id TEXT,season INTEGER,episode INTEGER,title TEXT,original_title TEXT,year INTEGER,rating REAL,votes INTEGER)")
            db.execute("INSERT INTO episodes VALUES (?,?,?,?,?,?,?,?,?)",
                       ("tt49029305",self.sid,1,9,"Girudo no Nakamatachi","Girudo no Nakamatachi",2026,9.3,1285))
            db.execute("INSERT INTO episodes VALUES (?,?,?,?,?,?,?,?,?)",
                       ("tt49029274",self.sid,1,12,"Satisufai","Satisufai",2026,8.3,283))

    def video(self, **kw):
        return dict({"id":self.sid+":1:9","season":1,"episode":9,
                     "title":"Comrades in the Guild","released":"2026-11-27",
                     "rating":"0","watchState":{"progress":180},"thumbnail":"unchanged"}, **kw)

    def enrich(self, *videos, anime=True):
        return er.enrich({"videos":list(videos)},self.sid,self.path,today=TODAY,anime=anime)

    def test_localized_alias_and_only_rating_fields_change(self):
        for anime in (True,False):
            v=self.video()
            before=copy.deepcopy(v)
            self.assertEqual(self.enrich(v,anime=anime)["added"],1)
            self.assertEqual(v,dict(before,rating=9.3,ratingSource="imdb"))

    def test_alias_evidence_required(self):
        for kw in ({"title":"Another title"},{"title":"Episode 9"},{"id":"kitsu:123:9"},
                   {"id":self.sid+":2:9"},{"season":2},{"episode":8},
                   {"released":"2025-11-27"},{"released":"2027-01-01"},
                   {"released":""},{"available":False},{"ids":{"imdb":"tt9999999"}}):
            with self.subTest(kw=kw):
                v=self.video(**kw)
                before=copy.deepcopy(v)
                self.assertEqual(self.enrich(v)["added"],0)
                self.assertEqual(v,before)

    def test_explicit_id_and_exact_title_paths(self):
        self.assertEqual(self.enrich(self.video(id="kitsu:123:9",ids={"imdb":"tt49029305"}))["added"],1)
        self.assertEqual(self.enrich(self.video(title="Girudo no Nakamatachi"))["added"],1)
        self.assertEqual(self.enrich(self.video(id="kitsu:123:9",title="Girudo no Nakamatachi"))["added"],0)

    def test_unreleased_and_native_preserved(self):
        future=self.video(id=self.sid+":1:12",episode=12,title="Satisfy",released="2026-12-18")
        self.assertEqual(self.enrich(future)["unreleased"],1)
        self.assertEqual(future["rating"],"0")
        native=self.video(rating=7.5,ratingSource="tmdb")
        self.assertEqual(self.enrich(native)["native"],1)
        self.assertEqual((native["rating"],native["ratingSource"]),(7.5,"tmdb"))

    def test_changed_imdb_identity_and_votes(self):
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE episodes SET votes=19 WHERE episode=9")
        self.assertEqual(self.enrich(self.video())["no_qualified_rating"],1)
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE episodes SET votes=20,episode_id='tt9999999' WHERE episode=9")
        self.assertEqual(self.enrich(self.video())["added"],0)

    def test_ambiguous_and_duplicate_slots(self):
        self.assertEqual(self.enrich(self.video(),self.video())["invalid_or_duplicate_pair"],2)
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO episodes VALUES (?,?,?,?,?,?,?,?,?)",
                       ("tt9999999",self.sid,1,9,"Other",None,2026,None,None))
        self.assertEqual(self.enrich(self.video())["missing_or_ambiguous_pair"],1)

    def test_no_generic_anime_numbering_fallback(self):
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE episodes SET title='Episode #1.9', original_title='Episode #1.9' WHERE episode=9")
        self.assertEqual(self.enrich(self.video(title="Episode 9"))["added"],0)
        self.assertEqual(self.enrich(self.video(title="Episode 9"),anime=False)["added"],1)

    def test_registry_applies_all_reviewed_slots(self):
        with sqlite3.connect(self.path) as db:
            db.execute("DELETE FROM episodes")
            for (sid,season,episode,eid,year),(_,original) in er.LOCALIZED_TITLE_ALIASES.items():
                db.execute("INSERT INTO episodes VALUES (?,?,?,?,?,?,?,?,?)",
                           (eid,sid,season,episode,original,original,year,8.0,20))
        videos=[self.video(id=f"{sid}:{season}:{episode}",season=season,episode=episode,
                           title=english,released="2026-10-02")
                for (sid,season,episode,eid,year),(english,_) in er.LOCALIZED_TITLE_ALIASES.items()]
        self.assertEqual(len(videos),12)
        self.assertEqual(self.enrich(*videos)["added"],12)
