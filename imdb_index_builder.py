#!/usr/bin/env python3
"""Host-only IMDb snapshot builder. Never runs on the metadata request path."""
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
SCHEMA = """
CREATE TABLE episodes (
 episode_id TEXT PRIMARY KEY, parent_id TEXT NOT NULL,
 season INTEGER NOT NULL, episode INTEGER NOT NULL,
 title TEXT, original_title TEXT, year INTEGER, rating REAL, votes INTEGER
) WITHOUT ROWID;
CREATE TABLE index_info (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE raw_ratings (id TEXT PRIMARY KEY, rating REAL NOT NULL, votes INTEGER NOT NULL) WITHOUT ROWID;
"""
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
        db.executescript(SCHEMA)
        for batch in batches(rating_rows(source("title.ratings"))):
            db.executemany("INSERT INTO raw_ratings VALUES (?,?,?)", batch)
        db.commit()
        raw_count = db.execute("SELECT count(*) FROM raw_ratings").fetchone()[0]
        print(f"ratings rows={raw_count:,}", flush=True)
        if raw_count < min_rows:
            raise ValueError("ratings dataset unexpectedly small")
        for batch in batches(episode_rows(source("title.episode"))):
            db.executemany("INSERT INTO episodes(episode_id,parent_id,season,episode) VALUES (?,?,?,?)", batch)
        db.commit()
        total = db.execute("SELECT count(*) FROM episodes").fetchone()[0]
        print(f"episode mapping rows={total:,}", flush=True)
        if total < min_rows:
            raise ValueError("episode dataset unexpectedly small")
        # Keep unrated mappings too: an unrated duplicate must veto an ambiguous pair.
        db.execute("UPDATE episodes SET (rating,votes) = "
                   "(SELECT rating,votes FROM raw_ratings WHERE id=episode_id) "
                   "WHERE episode_id IN (SELECT id FROM raw_ratings)")
        db.execute("DROP TABLE raw_ratings")
        db.commit()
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
            ("episode_rows", str(total)), ("rated_rows", str(rated)),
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
            return tuple(int(info[key]) for key in ("episode_rows", "rated_rows", "verified_rows"))
    except (sqlite3.Error, OSError, KeyError, ValueError):
        return None


def refresh(target):
    target = Path(target).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target.parent / ".refresh.lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("another IMDb refresh is running; skip", flush=True)
            return
        if shutil.disk_usage(target.parent).free < MIN_FREE:
            raise RuntimeError("require at least 5 GiB free for temporary index")
        previous = existing_counts(target)
        # Same filesystem so os.replace is atomic; old readers retain their inode.
        fd, name = tempfile.mkstemp(prefix=".imdb-build-", suffix=".sqlite", dir=target.parent)
        os.close(fd)
        temp = Path(name)
        try:
            counts = build_db(temp)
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
    args = parser.parse_args()
    refresh(args.output)
