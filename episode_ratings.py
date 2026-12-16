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

# Reviewed localized titles, keyed by parent, slot, episode tconst and year.
# Evidence: IMDb episode list + Crunchyroll English episode guide (2026-12-16).
# See docs/rating-identity.md. No scores or votes are embedded.
LOCALIZED_TITLE_ALIASES = {
    ("tt43691353", 1, i, eid, 2026): (english, original)
    for i, (eid, english, original) in enumerate((
        ("tt46060921", "Legendary Class", "Legendary Tenshoku"),
        ("tt47663851", "First Step Towards Being a Blacksmith", "Kajishokunin no Dai Ippo"),
        ("tt48502716", "Second Class", "Dai 2 Shokugyou"),
        ("tt48502717", "Item Crafting Face-Off", "Item Seisaku Taiketsu"),
        ("tt48502718", "Family's Trust", "Kazoku no Shinyou"),
        ("tt49025864", "First Boss Raid", "Hatsu no Bosu Reido"),
        ("tt49029396", "Pagma's Sword Dance", "Faguma no Kenbu"),
        ("tt49018544", "Yatan's High Priest", "Yatan no Saishichou"),
        ("tt49029305", "Comrades in the Guild", "Girudo no Nakamatachi"),
        ("tt49112622", "Perfect Metal", "Kanpeki na Kinzoku"),
        ("tt49018626", "Cursed Pope", "Norowareta Kyoukou"),
        ("tt49029274", "Satisfy", "Satisufai"),
    ), 1)
}


# Reviewed generic-title mapping: Doctor X: Mafia in White (2026).
# The local index and independent episode guide agree on all 12 aired slots.
# Only identity evidence is fixed; scores and votes always come from SQLite.
GENERIC_EPISODE_MAP = {
    ("tt39328047", 1, i): (eid, "2026-" + date)
    for i, (eid, date) in enumerate((
        ("tt39378379", "10-09"), ("tt45597123", "10-10"),
        ("tt45597125", "10-16"), ("tt45597126", "10-17"),
        ("tt45597128", "10-23"), ("tt45597130", "10-24"),
        ("tt45597132", "10-30"), ("tt45597134", "10-31"),
        ("tt45597137", "11-06"), ("tt45597138", "11-07"),
        ("tt45597143", "11-13"), ("tt45597147", "11-14"),
    ), 1)
}


# Generic titles encode a slot, not an episode name. Match the whole title
# and never infer a number from descriptive titles such as "Part 2: The End".
_GENERIC_PREFIX = r"(?:episode|ep|part|chapter|folge|episodio|episódio|épisode|tập|odcinek|серия|эпизод)"
_GENERIC_PATTERNS = (
    (re.compile(r"^" + _GENERIC_PREFIX + r"\.?\s*#?\s*([0-9]{1,8})\s*[.x]\s*([0-9]{1,8})$"), True),
    (re.compile(r"^s\s*([0-9]{1,8})\s*e\s*([0-9]{1,8})$"), True),
    (re.compile(r"^" + _GENERIC_PREFIX + r"\.?\s*#?\s*([0-9]{1,8})$"), False),
    (re.compile(r"^第\s*([0-9]{1,8})\s*[集話话回]$"), False),
    (re.compile(r"^(?:제\s*)?([0-9]{1,8})\s*화$"), False),
)


def generic_slot(value):
    if not isinstance(value, str):
        return None
    title = unicodedata.normalize("NFKC", value).strip().casefold()
    for pattern, has_season in _GENERIC_PATTERNS:
        match = pattern.fullmatch(title)
        if match:
            numbers = tuple(map(int, match.groups()))
            return numbers if has_season else (None, numbers[0])
    return None


def slot_agrees(slot, p):
    return slot is not None and slot[1] == p[1] and slot[0] in (None, p[0])


def verified_generic_episode(series_id, p, video, released, row):
    # Parent/pair uniqueness and explicit ID conflicts are checked by enrich.
    # A composite ID must independently agree with the supplied slot; a
    # generic title alone (or an opaque provider ID) is insufficient.
    if video.get("id") != f"{series_id}:{p[0]}:{p[1]}" or row["year"] != released.year:
        return False
    upstream = generic_slot(video.get("title") or video.get("name"))
    if not slot_agrees(upstream, p):
        return False
    known = [slot for slot in (generic_slot(row["title"]), generic_slot(row["original_title"]))
             if slot is not None]
    if not known or not all(slot_agrees(slot, p) for slot in known):
        return False
    # Keep existing independently reviewed date/episode-ID evidence stricter
    # for its known slots; all other series use the general rule above.
    expected = GENERIC_EPISODE_MAP.get((series_id, *p))
    if expected is not None and expected != (row["episode_id"], released.isoformat()):
        return False
    return True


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
    if not result or generic_slot(value) is not None or GENERIC.fullmatch(result) or result.isdecimal() or result in ("untitled", "tba", "tbd"):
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


def enrich(meta, series_id, path, min_votes=20, today=None, *, anime=False):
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
                composite_ok = v.get("id") == f"{series_id}:{p[0]}:{p[1]}"
                localized = LOCALIZED_TITLE_ALIASES.get((series_id, *p, row["episode_id"], row["year"]))
                localized_ok = bool(composite_ok and localized and key
                                    and key == title_key(localized[0])
                                    and title_key(localized[1]) in known)
                # Anime numbering may be absolute, split-cour or franchise-specific.
                # Without an explicit episode tconst, require the exact composite
                # and a real title/verified alias; never use generic-number-only
                # evidence for anime. Regular series keep the v1.0.2 behavior.
                generic_ok = not anime and verified_generic_episode(series_id, p, v, released, row)
                if anime and not composite_ok:
                    stats["unverified_anime_composite"] += 1
                    continue
                if not generic_ok and (not key or row["year"] is None or (key not in known and not alias_ok and not localized_ok)):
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
