#!/usr/bin/env python3
"""Bounded read-only hot-path profile. Run in existing RC.4 container.
Samples source prefixes; not a full build or a prediction of total wall time.
"""
import csv
import gzip
import io
import itertools
import json
import os
from pathlib import Path
import sys
import time
from contextlib import closing

sys.path.insert(0, "/app")
import imdb_index_builder as b
import episode_ratings as er

N = 200000
DB = Path(os.getenv("EPISODE_RATINGS_PATH", "/data/imdb-ratings.sqlite"))

def timed(name, fn):
    start, cpu = time.perf_counter(), time.process_time()
    result = fn()
    elapsed, used = time.perf_counter()-start, time.process_time()-cpu
    print(json.dumps({"stage":name,"wall_s":round(elapsed,3),"cpu_s":round(used,3),
                      "cpu_wall_ratio":round(used/max(elapsed,0.001),3)}), flush=True)
    return result

def sample(name):
    with b.open_dataset(name) as response, gzip.GzipFile(fileobj=response) as gz:
        with io.TextIOWrapper(gz, encoding="utf-8", newline="") as stream:
            return "".join(itertools.islice(stream, N+1))

def dictionaries(data):
    return csv.DictReader(io.StringIO(data), delimiter="\t", quoting=csv.QUOTE_NONE)

def positional(data):
    rows = csv.reader(io.StringIO(data), delimiter="\t", quoting=csv.QUOTE_NONE)
    header = next(rows)
    i,p,s,e = [header.index(k) for k in ("tconst","parentTconst","seasonNumber","episodeNumber")]
    for row in rows:
        ident,parent = row[i],row[p]
        season,episode = b.positive_int(row[s]),b.positive_int(row[e])
        if season and episode and b.IMDB_ID.fullmatch(ident) and b.IMDB_ID.fullmatch(parent) and ident != parent:
            yield ident,parent,season,episode

print("Sample-only profile, no persistent writes, no refresh, no scheduler changes.", flush=True)
print("CPU count:", os.cpu_count(), flush=True)
data = timed("episode_download_and_decompress_prefix", lambda: sample("title.episode"))
print("sample chars:", len(data), flush=True)
rows = timed("episode_current_dictreader_validation", lambda:list(b.episode_rows(dictionaries(data))))
new = timed("episode_positional_reader_validation", lambda:list(positional(data)))
assert rows == new, "parser parity failed"
print("parser parity: true; valid rows:",len(rows),flush=True)
del new,data
with closing(er.connect(DB)) as db:
    f = b.CandidateFilter(25)
    pf = b.CandidateFilter(24)
    def build_filters():
        for ident,parent,season,episode in db.execute("SELECT episode_id,parent_id,season,episode FROM episodes WHERE rating IS NOT NULL"):
            f.add(ident)
            pf.add((parent,season,episode))
    timed("build_filters_from_active_snapshot",build_filters)
    ids = timed("episode_id_bloom_only",lambda:[r[0] for r in rows if r[0] in f])
    pairs = timed("episode_pair_bloom_only",lambda:[r for r in rows if (r[1],r[2],r[3]) in pf])
    print("candidate ids:",len(ids),"candidate pairs:",len(pairs),flush=True)
    def lookup_ids():
        return sum(db.execute("SELECT 1 FROM episodes WHERE episode_id=? AND rating IS NOT NULL",(ident,)).fetchone() is not None for ident in ids)
    print("exact id matches:", timed("readonly_exact_id_lookup",lookup_ids),flush=True)
    # Active table is only a proxy for the original staging-table SQL cost.
    def lookup_pairs():
        return sum(db.execute("SELECT 1 FROM episodes WHERE parent_id=? AND season=? AND episode=? LIMIT 1",r[1:]).fetchone() is not None for r in pairs)
    print("exact pair matches:",timed("readonly_exact_pair_lookup",lookup_pairs),flush=True)
    del pf,pairs,ids,rows
    data = timed("basics_download_and_decompress_prefix",lambda:sample("title.basics"))
    baseline = timed("basics_unfiltered_parse",lambda:list(b.basics_rows(dictionaries(data))))
    filtered = timed("basics_filtered_parse",lambda:list(b.basics_rows(dictionaries(data),f)))
    assert filtered == [r for r in baseline if r[3] in f], "title candidate parity failed"
    print("basics parsed:",len(baseline),"candidates:",len(filtered), "parity: true",flush=True)
print("Profile complete; no active database changes. Prefix samples and read-only SQL are not full-refresh benchmarks.",flush=True)
