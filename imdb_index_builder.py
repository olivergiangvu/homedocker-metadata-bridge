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
import subprocess
import tempfile
import time
import urllib.request
from contextlib import closing, contextmanager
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


def open_dataset(name):
    request = urllib.request.Request(BASE + name + ".tsv.gz", headers={"User-Agent": "HomeDockerMetadataAggregator/0.5"})
    return urllib.request.urlopen(request, timeout=90)


def read_tsv(response):
    with gzip.GzipFile(fileobj=response) as gz:
        with io.TextIOWrapper(gz, encoding="utf-8", newline="") as stream:
            yield from csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)


def tsv(name):
    with open_dataset(name) as response:
        yield from read_tsv(response)


@contextmanager
def episode_passes(source, directory):
    """Two passes over the identical mapping snapshot; one network download."""
    if source is not tsv:
        yield lambda: source("title.episode")
        return
    started = time.monotonic()
    # Anonymous compressed spool is closed on every exit, including child death.
    with tempfile.TemporaryFile(dir=directory) as spool:
        with open_dataset("title.episode") as response:
            shutil.copyfileobj(response, spool, length=1024 * 1024)
        print(f"episode compressed spool bytes={spool.tell():,} seconds={time.monotonic()-started:.1f}", flush=True)
        def replay():
            spool.seek(0)
            yield from read_tsv(spool)
        yield replay


class CandidateFilter:
    """Fixed-size Bloom prefilter. Never authoritative: SQL checks all positives.

    Two independent sections of the process-local hash select bits. Only used
    within one build; no persisted hash or probabilistic identity decision.
    """
    def __init__(self, bits=25):
        self.mask = (1 << bits) - 1
        self.data = bytearray((1 << bits) // 8)

    def add(self, key):
        h = hash(key)
        for pos in (h & self.mask, (h >> 32) & self.mask):
            self.data[pos >> 3] |= 1 << (pos & 7)

    def __contains__(self, key):
        h = hash(key)
        a, b = h & self.mask, (h >> 32) & self.mask
        return bool(self.data[a >> 3] & (1 << (a & 7)) and self.data[b >> 3] & (1 << (b & 7)))


def stage_log(name, start, count):
    print(f"{name} rows={count:,} seconds={time.monotonic()-start:.1f}", flush=True)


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


def basics_rows(rows, candidates=None):
    for r in rows:
        if r["titleType"] != "tvEpisode":
            continue
        ident = r["tconst"]
        if candidates is not None and ident not in candidates:
            continue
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
        rating_filter = CandidateFilter(25)
        phase = time.monotonic()
        def ratings():
            for row in rating_rows(source("title.ratings")):
                rating_filter.add(row[0])
                yield row
        for batch in batches(ratings()):
            db.executemany("INSERT INTO raw_ratings VALUES (?,?,?)", batch)
        db.commit()
        raw_count = db.execute("SELECT count(*) FROM raw_ratings").fetchone()[0]
        stage_log("ratings", phase, raw_count)
        if raw_count < min_rows:
            raise ValueError("ratings dataset unexpectedly small")
        total = 0
        with episode_passes(source, path.parent) as replay:
            phase = time.monotonic()
            def rated_candidates():
                nonlocal total
                for ident, parent, season, episode in episode_rows(replay()):
                    total += 1
                    if total % 1000000 == 0:
                        stage_log("episode pass1 progress", phase, total)
                    if ident in rating_filter:
                        yield ident, parent, season, episode, ident
            for batch in batches(rated_candidates()):
                db.executemany("INSERT INTO episodes(episode_id,parent_id,season,episode,rating,votes) "
                               "SELECT ?,?,?,?,rating,votes FROM raw_ratings WHERE id=?", batch)
            db.commit()
            stage_log("episode pass1 scanned", phase, total)
            if total < min_rows:
                raise ValueError("episode dataset unexpectedly small")
            db.execute("CREATE TEMP TABLE rated_pairs (parent_id TEXT, season INTEGER, episode INTEGER, "
                       "PRIMARY KEY(parent_id,season,episode)) WITHOUT ROWID")
            db.execute("INSERT OR IGNORE INTO rated_pairs SELECT parent_id,season,episode FROM episodes")
            pair_filter = CandidateFilter(24)
            for row in db.execute("SELECT parent_id,season,episode FROM rated_pairs"):
                pair_filter.add(row)
            phase = time.monotonic()
            second_total = 0
            def sibling_candidates():
                nonlocal second_total
                for ident, parent, season, episode in episode_rows(replay()):
                    second_total += 1
                    if second_total % 1000000 == 0:
                        stage_log("episode pass2 progress", phase, second_total)
                    if (parent, season, episode) in pair_filter:
                        # Exact checks exclude already-rated IDs and false positives.
                        yield ident, parent, season, episode, parent, season, episode, ident
            for batch in batches(sibling_candidates()):
                db.executemany("INSERT INTO episodes(episode_id,parent_id,season,episode) "
                               "SELECT ?,?,?,? WHERE EXISTS (SELECT 1 FROM rated_pairs WHERE parent_id=? AND season=? AND episode=?) "
                               "AND NOT EXISTS (SELECT 1 FROM raw_ratings WHERE id=?)", batch)
            if second_total != total:
                raise ValueError("episode replay count changed")
            stage_log("episode pass2 scanned", phase, second_total)
        db.execute("DROP TABLE rated_pairs")
        db.execute("DROP TABLE raw_ratings")
        db.commit()
        del rating_filter, pair_filter
        stored = db.execute("SELECT count(*) FROM episodes").fetchone()[0]
        print(f"compact stored rows={stored:,}; removed unrated-only mappings={total-stored:,}", flush=True)
        title_filter = CandidateFilter(24)
        for (ident,) in db.execute("SELECT episode_id FROM episodes WHERE rating IS NOT NULL"):
            title_filter.add(ident)
        phase = time.monotonic()
        title_count = 0
        for batch in batches(basics_rows(source("title.basics"), title_filter)):
            db.executemany("UPDATE episodes SET title=?, original_title=?, year=? "
                           "WHERE episode_id=? AND rating IS NOT NULL", batch)
            title_count += len(batch)
            if title_count % 100000 == 0:
                stage_log("title candidate progress", phase, title_count)
        db.commit()
        stage_log("title candidates", phase, title_count)
        del title_filter
        rated, verified = validate_index(db, total, stored, min_rows, canaries)

    print(f"index built in {time.monotonic()-started:.1f}s; bytes={path.stat().st_size:,}", flush=True)
    return total, rated, verified


def validate_index(db, total, stored, min_rows, canaries):
    phase = time.monotonic()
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
    stage_log("index/validation", phase, stored)
    return rated, verified


NATIVE = Path(__file__).with_name("imdb-native")


def native_phase(path, phase, stream, binary, file_input=False):
    """Run the compiled scanner against the unpublished snapshot only."""
    command = [str(binary), phase, str(path)]
    if file_input:
        result = subprocess.run(command, stdin=stream, stdout=subprocess.PIPE, check=True)
        return int(result.stdout.strip())
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
        try:
            shutil.copyfileobj(stream, child.stdin, length=256 * 1024)
            child.stdin.close()
            output = child.stdout.read()
            if child.wait() != 0:
                raise RuntimeError("native import failed: " + phase)
            return int(output.strip())
        except BaseException:
            if child.poll() is None:
                child.kill()
            child.wait()
            raise


def build_native_db(path, opener=open_dataset, binary=NATIVE, min_rows=100000, canaries=CANARIES):
    started = time.monotonic()
    def prepare(db):
        db.executescript("PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; "
                         "PRAGMA temp_store=FILE; PRAGMA cache_size=-16384;")
    with closing(sqlite3.connect(path)) as db:
        prepare(db)
        db.executescript(SCHEMA + RAW_RATINGS_SCHEMA.replace("TEMP TABLE", "TABLE"))
    with opener("title.ratings") as stream:
        raw_count = native_phase(path, "ratings", stream, binary)
    if raw_count < min_rows:
        raise ValueError("ratings dataset unexpectedly small")
    with tempfile.TemporaryFile(dir=path.parent) as spool:
        phase = time.monotonic()
        with opener("title.episode") as stream:
            shutil.copyfileobj(stream, spool, length=1024 * 1024)
        print(f"episode compressed spool bytes={spool.tell():,} seconds={time.monotonic()-phase:.1f}", flush=True)
        spool.flush()
        spool.seek(0)
        total = native_phase(path, "rated", spool, binary, file_input=True)
        if total < min_rows:
            raise ValueError("episode dataset unexpectedly small")
        with closing(sqlite3.connect(path)) as db:
            prepare(db)
            db.executescript("CREATE TABLE rated_pairs(parent_id TEXT,season INTEGER,episode INTEGER,"
                             "PRIMARY KEY(parent_id,season,episode)) WITHOUT ROWID;"
                             "INSERT OR IGNORE INTO rated_pairs SELECT parent_id,season,episode FROM episodes;")
        spool.seek(0)
        if native_phase(path, "siblings", spool, binary, file_input=True) != total:
            raise ValueError("episode replay count changed")
    with closing(sqlite3.connect(path)) as db:
        prepare(db)
        db.executescript("DROP TABLE rated_pairs; DROP TABLE raw_ratings;")
        stored = db.execute("SELECT count(*) FROM episodes").fetchone()[0]
    print(f"compact stored rows={stored:,}; removed unrated-only mappings={total-stored:,}", flush=True)
    with opener("title.basics") as stream:
        native_phase(path, "titles", stream, binary)
    with closing(sqlite3.connect(path)) as db:
        prepare(db)
        rated, verified = validate_index(db, total, stored, min_rows, canaries)
    print(f"native index built in {time.monotonic()-started:.1f}s; bytes={path.stat().st_size:,}", flush=True)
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
            counts = (compact_db(target, temp) if compact_only else
                      build_native_db(temp) if NATIVE.is_file() else build_db(temp))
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
        os.nice(10)
        # BusyBox ionice is not guaranteed in every base image. Best effort only.
        if shutil.which("ionice"):
            subprocess.run(["ionice", "-c", "2", "-n", "7", "-p", str(os.getpid())], check=False)
    refresh(args.output, compact_only=args.compact_existing)
