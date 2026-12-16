"""Read-only, fail-open IMDb episode enrichment; no network or catalog work."""
import datetime as dt
import logging
import math
import re
import sqlite3
import unicodedata
from collections import Counter
from contextlib import closing
from pathlib import Path

LOG = logging.getLogger("metadata-bridge")
SCHEMA_VERSION = 1
IMDB_ID = re.compile(r"tt[0-9]+")
GENERIC = re.compile(r"(?:episode|ep|part|chapter|folge|episodio|episódio|tập|第)\s*[\d\s.]+$")
MAX_SERIES_ROWS = 20000
# Verified pair-specific alias; never apply to other series or episode IDs.
TITLE_ALIASES = {("tt0141842", 1, 1, "tt0705282", 1999): ("the sopranos", "pilot")}


def valid_rating(value):
    if isinstance(value, bool):
        return False
    try:
        number = float(value)
        return math.isfinite(number) and 0 < number <= 10
    except (TypeError, ValueError, OverflowError):
        return False


def pair(video):
    vals = (video.get("season"), video.get("episode"))
    if any(isinstance(v, bool) or not isinstance(v, (str, int))
           or not re.fullmatch(r"[0-9]{1,8}", str(v)) for v in vals):
        return None
    result = tuple(map(int, vals))
    return result if min(result) > 0 else None


def title_key(value):
    if not isinstance(value, str):
        return ""
    normalized = unicodedata.normalize("NFKC", value).casefold().replace("&", " and ")
    words = re.findall(r"[^\W_]+", normalized)
    words = ["judgment" if word == "judgement" else word for word in words]
    result = " ".join(words)
    if not result or GENERIC.fullmatch(result) or result.isdecimal() or result in ("untitled", "tba", "tbd"):
        return ""
    return result


def episode_ids(video):
    # A Stremio composite video id contains the SERIES id, never an episode tconst.
    nested = video.get("ids")
    nested = nested if isinstance(nested, dict) else {}
    values = (nested.get("imdb"), video.get("_imdbId"), video.get("imdb_id"), video.get("id"))
    return {v for v in values if isinstance(v, str) and IMDB_ID.fullmatch(v)}


def connect(path):
    db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro&immutable=1", uri=True, timeout=0.1)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA cache_size=-2048")
        if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
            raise ValueError("unsupported IMDb index schema")
        return db
    except BaseException:
        db.close()
        raise


def status(path):
    try:
        with closing(connect(path)) as db:
            info = dict(db.execute("SELECT key,value FROM index_info").fetchall())
            built = dt.datetime.fromisoformat(info["built_at"])
            age = max(0, int((dt.datetime.now(dt.timezone.utc) - built).total_seconds()))
            return {"status": "ready", "age_seconds": age, "built_at": info["built_at"],
                    "episode_rows": int(info["episode_rows"]), "mapping_rows": int(info.get("mapping_rows", info["episode_rows"])),
                    "rated_rows": int(info["rated_rows"]), "layout": info.get("layout", "full-v1"),
                    "bytes": Path(path).stat().st_size, "schema": SCHEMA_VERSION}
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError):
        return {"status": "unavailable"}


def enrich(meta, series_id, path, min_votes=20, today=None):
    """Return counters. Attribute only ratings added by this IMDb lookup."""
    stats = Counter()
    if not isinstance(meta, dict) or not isinstance(series_id, str) or not IMDB_ID.fullmatch(series_id):
        return stats
    videos = meta.get("videos")
    if not isinstance(videos, list) or not videos:
        return stats
    today = today or dt.datetime.now(dt.timezone.utc).date()
    pairs = Counter(pair(v) for v in videos if isinstance(v, dict))
    pending = []
    for v in videos:
        if not isinstance(v, dict):
            continue
        if valid_rating(v.get("rating")):
            stats["native"] += 1
            continue
        p = pair(v)
        if not p or pairs[p] != 1:
            stats["invalid_or_duplicate_pair"] += 1
            continue
        if v.get("available") is False:
            stats["unreleased"] += 1
            continue
        try:
            released = dt.date.fromisoformat(str(v.get("released") or v.get("airDate") or "")[:10])
        except ValueError:
            stats["unverified_date"] += 1
            continue
        if released > today:
            stats["unreleased"] += 1
            continue
        raw_id = v.get("id")
        if isinstance(raw_id, str):
            composite = re.fullmatch(r"(tt[0-9]+):([0-9]+):([0-9]+)", raw_id)
            if composite and (composite[1] != series_id or (int(composite[2]), int(composite[3])) != p):
                stats["id_conflict"] += 1
                continue
        ids = episode_ids(v)
        # Explicit parent-as-episode or conflicting ids are not accepted.
        if len(ids) > 1 or series_id in ids:
            stats["id_conflict"] += 1
            continue
        pending.append((v, p, released, ids))
    if not pending:
        return stats
    try:
        with closing(connect(path)) as db:
            rows = db.execute(
                "SELECT episode_id, season, episode, title, original_title, year, rating, votes "
                "FROM episodes WHERE parent_id=? LIMIT ?", (series_id, MAX_SERIES_ROWS + 1)
            ).fetchall()
        if len(rows) > MAX_SERIES_ROWS:
            stats["oversized_series"] += 1
            return stats
        by_pair = {}
        for row in rows:
            by_pair.setdefault((row["season"], row["episode"]), []).append(row)
        changes = []
        for v, p, released, ids in pending:
            candidates = by_pair.get(p, [])
            if len(candidates) != 1:
                stats["missing_or_ambiguous_pair"] += 1
                continue
            row = candidates[0]
            if ids and row["episode_id"] not in ids:
                stats["id_conflict"] += 1
                continue
            if row["year"] is not None and released.year != row["year"]:
                stats["year_conflict"] += 1
                continue
            if not ids:
                key = title_key(v.get("title") or v.get("name"))
                known = (title_key(row["title"]), title_key(row["original_title"]))
                alias = TITLE_ALIASES.get((series_id, *p, row["episode_id"], row["year"]))
                alias_ok = bool(alias and key == alias[0] and alias[1] in known)
                if not key or row["year"] is None or (key not in known and not alias_ok):
                    stats["unverified_title_year"] += 1
                    continue
            if not valid_rating(row["rating"]) or row["votes"] is None or row["votes"] < min_votes:
                stats["no_qualified_rating"] += 1
                continue
            changes.append((v, float(row["rating"])))
        for v, rating in changes:
            v["rating"] = rating
            v["ratingSource"] = "imdb"
        stats["added"] = len(changes)
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError, OverflowError):
        stats["index_unavailable"] += 1
    return stats
