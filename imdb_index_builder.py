#!/usr/bin/env python3
"""Offline IMDb snapshot builder. Never runs on the metadata request path."""
import argparse
import csv
import datetime as dt
import fcntl
import gzip
import io
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import time
import urllib.request
from contextlib import closing
from episode_ratings import SCHEMA_VERSION, valid_rating, IMDB_ID

BASE = "https://datasets.imdbws.com/"
BATCH = 10000
MIN_FREE = 5 * 1024**3
COMPACT_MIN_FREE = 1024**3
LAYOUT = "rated-plus-ambiguity-v1"
SCHEMA = """
CREATE TABLE episodes (
 episode_id TEXT PRIMARY KEY, parent_id TEXT NOT NULL,
 season INTEGER NOT NULL, episode INTEGER NOT NULL,
 title TEXT, original_title TEXT, year INTEGER, rating REAL, votes INTEGER
) WITHOUT ROWID;
CREATE TABLE index_info (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
"""
RAW_RATINGS_SCHEMA = "CREATE TEMP TABLE raw_ratings (id TEXT PRIMARY KEY, rating REAL NOT NULL, votes INTEGER NOT NULL) WITHOUT ROWID;"
CANARIES = (("tt0903747", "tt0959621"), ("tt0944947", "tt1480055"))


def tsv(name):
    request = urllib.request.Request(BASE + name + ".tsv.gz", headers={"User-Agent": "HomeDockerMetadataAggregator/0.5"})
    with urllib.request.urlopen(request, timeout=90) as response:
        with gzip.GzipFile(fileobj=response) as gz:
            with io.TextIOWrapper(gz, encoding="utf-8", newline="") as stream:
                yield from csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)


def batches(rows, size=BATCH):
    batch = []
    for row in rows:
        if row is not None:
            batch.append(row)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


def positive_int(s):
    if isinstance(s, str) and s.isascii() and s.isdecimal() and len(s) <= 8:
        value = int(s)
        return value if value > 0 else None
    return None


def rating_rows(rows):
    for r in rows:
        ident, rating, votes = r["tconst"], r["averageRating"], positive_int(r["numVotes"])
        if IMDB_ID.fullmatch(ident) and votes is not None and valid_rating(rating):
            yield ident, float(rating), votes


def episode_rows(rows):
    for r in rows:
        ident, parent = r["tconst"], r["parentTconst"]
        season, episode = positive_int(r["seasonNumber"]), positive_int(r["episodeNumber"])
        if season and episode and IMDB_ID.fullmatch(ident) and IMDB_ID.fullmatch(parent) and ident != parent:
            yield ident, parent, season, episode


def basics_rows(rows):
    for r in rows:
        if r["titleType"] != "tvEpisode":
            continue
        ident = r["tconst"]
        if not IMDB_ID.fullmatch(ident):
            continue
        year = positive_int(r["startYear"])
        if year is not None and not 1800 <= year <= 2200:
            year = None
        yield (None if r["primaryTitle"] == r"\N" else r["primaryTitle"],
               None if r["originalTitle"] == r"\N" else r["originalTitle"], year, ident)


def build_db(path, source=tsv, min_rows=100000, canaries=CANARIES):
    started = time.monotonic()
    with closing(sqlite3.connect(path)) as db:
        # This is an unpublished disposable file; never modify the live snapshot.
        db.execute("PRAGMA journal_mode=OFF")
        db.execute("PRAGMA synchronous=OFF")
        db.execute("PRAGMA temp_store=FILE")
        db.execute("PRAGMA cache_size=-16384")
        db.execute("PRAGMA page_size=4096")
        db.executescript(SCHEMA + RAW_RATINGS_SCHEMA)
        db.execute("PRAGMA temp.cache_size=-16384")
        db.execute("CREATE TEMP TABLE mappings (episode_id TEXT PRIMARY KEY, parent_id TEXT NOT NULL, season INTEGER NOT NULL, episode INTEGER NOT NULL) WITHOUT ROWID")
        for batch in batches(rating_rows(source("title.ratings"))):
            db.executemany("INSERT INTO raw_ratings VALUES (?,?,?)", batch)
        db.commit()
        raw_count = db.execute("SELECT count(*) FROM raw_ratings").fetchone()[0]
        print(f"ratings rows={raw_count:,}", flush=True)
        if raw_count < min_rows:
            raise ValueError("ratings dataset unexpectedly small")
        for batch in batches(episode_rows(source("title.episode"))):
            db.executemany("INSERT INTO mappings VALUES (?,?,?,?)", batch)
        db.commit()
        total = db.execute("SELECT count(*) FROM mappings").fetchone()[0]
        print(f"episode mapping rows={total:,}", flush=True)
        if total < min_rows:
            raise ValueError("episode dataset unexpectedly small")
        # Full mapping staging is temporary. Publish only rated slots and
        # their ambiguity siblings; never write millions of irrelevant rows
        # into the final database and then delete them.
        db.execute("INSERT INTO episodes(episode_id,parent_id,season,episode,rating,votes) "
                   "SELECT m.episode_id,m.parent_id,m.season,m.episode,r.rating,r.votes "
                   "FROM raw_ratings r JOIN mappings m ON m.episode_id=r.id")
        db.execute("CREATE TEMP TABLE rated_pairs AS SELECT DISTINCT parent_id,season,episode FROM episodes")
        db.execute("CREATE INDEX temp.mapping_pair ON mappings(parent_id,season,episode)")
        db.execute("INSERT INTO episodes(episode_id,parent_id,season,episode) "
                   "SELECT m.episode_id,m.parent_id,m.season,m.episode FROM rated_pairs p "
                   "JOIN mappings m ON m.parent_id=p.parent_id AND m.season=p.season AND m.episode=p.episode "
                   "LEFT JOIN raw_ratings r ON r.id=m.episode_id WHERE r.id IS NULL")
        db.execute("DROP TABLE rated_pairs")
        db.execute("DROP TABLE mappings")
        db.execute("DROP TABLE raw_ratings")
        db.commit()
        stored = db.execute("SELECT count(*) FROM episodes").fetchone()[0]
        print(f"compact stored rows={stored:,}; removed unrated-only mappings={total-stored:,}", flush=True)
        for batch in batches(basics_rows(source("title.basics"))):
            db.executemany("UPDATE episodes SET title=?, original_title=?, year=? "
                           "WHERE episode_id=? AND rating IS NOT NULL", batch)
        db.commit()
        db.execute("CREATE INDEX episodes_parent_pair ON episodes(parent_id,season,episode)")
        rated = db.execute("SELECT count(*) FROM episodes WHERE rating IS NOT NULL").fetchone()[0]
        verified = db.execute("SELECT count(*) FROM episodes WHERE rating IS NOT NULL AND title IS NOT NULL AND year IS NOT NULL").fetchone()[0]
        print(f"rated={rated:,} rated_with_title_year={verified:,}", flush=True)
        if rated < min_rows or verified < min_rows or verified < rated * 0.75:
            raise ValueError("rating/title join unexpectedly incomplete")
        for parent, ident in canaries:
            row = db.execute("SELECT parent_id,season,episode,rating,votes,title,year FROM episodes WHERE episode_id=?", (ident,)).fetchone()
            if not row or row[:3] != (parent, 1, 1) or not valid_rating(row[3]) or row[4] < 20 or not row[5] or not row[6]:
                raise ValueError("IMDb canary validation failed")
        db.executemany("INSERT INTO index_info VALUES (?,?)", [
            ("built_at", dt.datetime.now(dt.timezone.utc).isoformat()),
            ("episode_rows", str(stored)), ("mapping_rows", str(total)), ("layout", LAYOUT), ("rated_rows", str(rated)),
            ("verified_rows", str(verified)), ("source", "IMDb official non-commercial datasets")])
        db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        db.commit()
        db.execute("VACUUM")
        if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError("SQLite integrity check failed")
    print(f"index built in {time.monotonic()-started:.1f}s; bytes={path.stat().st_size:,}", flush=True)
    return total, rated, verified


def existing_counts(path):
    if not path.is_file():
        return None
    from episode_ratings import connect
    try:
        with closing(connect(path)) as db:
            info = dict(db.execute("SELECT key,value FROM index_info"))
            return (int(info.get("mapping_rows", info["episode_rows"])), int(info["rated_rows"]), int(info["verified_rows"]))
    except (sqlite3.Error, OSError, KeyError, ValueError):
        return None


def compact_db(source_path, target_path):
    """Copy only useful rows from the existing immutable snapshot, no downloads."""
    from episode_ratings import connect
    with closing(connect(source_path)) as old:
        info = dict(old.execute("SELECT key,value FROM index_info"))
        mapping_rows = int(info.get("mapping_rows", info["episode_rows"]))
        expected_rated = int(info["rated_rows"])
        expected_verified = int(info["verified_rows"])
    with closing(sqlite3.connect(target_path, uri=True)) as db:
        db.execute("PRAGMA journal_mode=OFF")
        db.execute("PRAGMA synchronous=OFF")
        db.execute("PRAGMA temp_store=FILE")
        db.execute("PRAGMA cache_size=-16384")
        db.executescript(SCHEMA)
        db.execute("ATTACH DATABASE ? AS old", (Path(source_path).resolve().as_uri()+"?mode=ro&immutable=1",))
        db.execute("INSERT INTO episodes SELECT * FROM old.episodes WHERE rating IS NOT NULL")
        db.execute("CREATE TEMP TABLE rated_pairs AS SELECT DISTINCT parent_id,season,episode FROM episodes")
        db.execute("INSERT INTO episodes SELECT e.* FROM rated_pairs p JOIN old.episodes e "
                   "ON e.parent_id=p.parent_id AND e.season=p.season AND e.episode=p.episode WHERE e.rating IS NULL")
        expected = db.execute("SELECT count(*) FROM rated_pairs p JOIN old.episodes e "
                              "ON e.parent_id=p.parent_id AND e.season=p.season AND e.episode=p.episode").fetchone()[0]
        stored = db.execute("SELECT count(*) FROM episodes").fetchone()[0]
        rated = db.execute("SELECT count(*) FROM episodes WHERE rating IS NOT NULL").fetchone()[0]
        verified = db.execute("SELECT count(*) FROM episodes WHERE rating IS NOT NULL AND title IS NOT NULL AND year IS NOT NULL").fetchone()[0]
        if stored != expected or rated != expected_rated or verified != expected_verified:
            raise ValueError("compact snapshot coverage mismatch")
        mismatch = db.execute("SELECT 1 FROM episodes e LEFT JOIN old.episodes o ON o.episode_id=e.episode_id "
                              "WHERE o.episode_id IS NULL OR NOT (e.parent_id IS o.parent_id AND e.season IS o.season "
                              "AND e.episode IS o.episode AND e.title IS o.title AND e.original_title IS o.original_title "
                              "AND e.year IS o.year AND e.rating IS o.rating AND e.votes IS o.votes) LIMIT 1").fetchone()
        if mismatch:
            raise ValueError("compact snapshot row mismatch")
        db.execute("DROP TABLE rated_pairs")
        db.execute("CREATE INDEX episodes_parent_pair ON episodes(parent_id,season,episode)")
        info.update(episode_rows=str(stored), mapping_rows=str(mapping_rows), layout=LAYOUT,
                    compacted_at=dt.datetime.now(dt.timezone.utc).isoformat())
        db.executemany("INSERT INTO index_info VALUES (?,?)", info.items())
        db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        db.commit()
        db.execute("DETACH DATABASE old")
        if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError("compact SQLite integrity check failed")
    print(f"compact mappings={mapping_rows:,} stored={stored:,} rated={rated:,} bytes={target_path.stat().st_size:,}", flush=True)
    return mapping_rows, rated, verified


def refresh(target, compact_only=False):
    target = Path(target).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target.parent / ".refresh.lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("another IMDb refresh is running; retry later")
        if compact_only:
            if not target.is_file():
                raise ValueError("no existing index to compact")
            from episode_ratings import connect
            with closing(connect(target)) as db:
                info = dict(db.execute("SELECT key,value FROM index_info"))
            if info.get("layout") == LAYOUT:
                print("existing IMDb snapshot already compact; no writes", flush=True)
                return
        required = COMPACT_MIN_FREE if compact_only else MIN_FREE
        if shutil.disk_usage(target.parent).free < required:
            raise RuntimeError(f"require at least {required // 1024**3} GiB free for temporary index")
        # Only clean our abandoned unpublished files, under the exclusive lock.
        for orphan in target.parent.glob(".imdb-build-*.sqlite"):
            if orphan.is_file() and not orphan.is_symlink():
                orphan.unlink()
        previous = existing_counts(target)
        # Same filesystem so os.replace is atomic; old readers retain their inode.
        fd, name = tempfile.mkstemp(prefix=".imdb-build-", suffix=".sqlite", dir=target.parent)
        os.close(fd)
        temp = Path(name)
        try:
            counts = compact_db(target, temp) if compact_only else build_db(temp)
            if previous and any(new < old * 0.8 for new, old in zip(counts, previous)):
                raise ValueError("snapshot coverage dropped by more than 20%; preserve previous index")
            temp.chmod(0o644)
            with temp.open("rb") as snapshot:
                os.fsync(snapshot.fileno())
            os.replace(temp, target)
            dirfd = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(dirfd)
            finally:
                os.close(dirfd)
            print("IMDb index published atomically", flush=True)
        finally:
            temp.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    parser.add_argument("--compact-existing", action="store_true", help="compact current snapshot without downloads; preserve source age")
    parser.add_argument("--low-priority", action="store_true")
    args = parser.parse_args()
    if args.low_priority:
        os.nice(15)
        # BusyBox ionice is not guaranteed in every base image. Best effort only.
        if shutil.which("ionice"):
            import subprocess
            subprocess.run(["ionice", "-c", "3", "-p", str(os.getpid())], check=False)
    refresh(args.output, compact_only=args.compact_existing)
