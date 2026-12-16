"""Container-owned weekly IMDb maintenance; no host scheduler dependency."""
import argparse
import datetime as dt
import fcntl
import json
import logging
import os
from pathlib import Path
import subprocess
import signal
import sys
import tempfile
import threading
import time
from contextlib import contextmanager

import episode_ratings

LOG = logging.getLogger("metadata-bridge")
LOCAL = dt.timezone(dt.timedelta(hours=7))
RETRY_SECONDS = 1800
MAX_ATTEMPTS = 3
TIMEOUT = 10800
POLL = 60


def weekly_slot(now):
    local = dt.datetime.fromtimestamp(now, LOCAL)
    slot = (local - dt.timedelta(days=local.weekday())).replace(hour=4, minute=20, second=0, microsecond=0)
    if slot > local:
        slot -= dt.timedelta(days=7)
    return int(slot.timestamp())


def read_state(path):
    try:
        value = json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    if not isinstance(value, dict) or value.get("phase") not in ("running", "retry", "success", "exhausted"):
        raise ValueError("invalid refresh state")
    if not all(isinstance(value.get(k), int) and not isinstance(value.get(k), bool)
               for k in ("slot", "attempts", "next_at")) or not 0 <= value["attempts"] <= MAX_ATTEMPTS:
        raise ValueError("invalid refresh counters")
    return value


def save_state(path, state):
    fd, name = tempfile.mkstemp(prefix=".refresh-state-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(state, f, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
        dfd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        Path(name).unlink(missing_ok=True)


def decision(state, now, fresh=False, force=False):
    slot = weekly_slot(now)
    if force:
        return {"slot": slot, "attempts": 0, "phase": "retry", "next_at": int(now)}
    if state.get("slot") != slot:
        return {"slot": slot, "attempts": 0, "phase": "success" if fresh else "retry", "next_at": int(now)}
    if state["phase"] == "running":
        # Previous container exited while the attempt was in progress.
        return finish(state, now, False)
    return state


def finish(state, now, success):
    return dict(state, phase="success" if success else ("exhausted" if state["attempts"] >= MAX_ATTEMPTS else "retry"),
                next_at=int(now) if success else int(now) + RETRY_SECONDS)


def snapshot_fresh(db, slot):
    info = episode_ratings.status(db)
    if info.get("status") != "ready":
        return False
    return dt.datetime.fromisoformat(info["built_at"]).timestamp() >= slot


@contextmanager
def scheduler_lock(directory):
    with (directory / ".scheduler.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def execute_builder(db):
    # The child has its own lower CPU scheduling priority, not the HTTP server.
    # A timed-out builder can own a native child. Terminate its entire
    # process group before releasing the scheduler lock.
    command = [sys.executable, "-B", str(Path(__file__).with_name("imdb_index_builder.py")),
               "--output", str(db), "--low-priority"]
    with subprocess.Popen(command, start_new_session=True) as child:
        try:
            return child.wait(timeout=TIMEOUT) == 0
        except BaseException:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait()
            raise


def tick(db, force=False, clock=time.time, runner=execute_builder):
    db = Path(db)
    directory = db.parent
    state_path = directory / "refresh-state.json"
    with scheduler_lock(directory) as locked:
        if not locked:
            return "busy"
        # Crash leftovers from our atomic state writes; only under scheduler lock.
        for orphan in directory.glob(".refresh-state-*"):
            if orphan.is_file() and not orphan.is_symlink():
                orphan.unlink()
        now = clock()
        old = read_state(state_path)
        fresh = snapshot_fresh(db, weekly_slot(now)) if old.get("slot") != weekly_slot(now) and not force else False
        state = decision(old, now, fresh, force)
        if state["phase"] == "success" and not db.is_file():
            # A previously published snapshot was removed; bootstrap without waiting a week.
            state = {"slot": weekly_slot(now), "attempts": 0, "phase": "retry", "next_at": int(now)}
        if state != old:
            save_state(state_path, state)
        if state["phase"] != "retry" or now < state["next_at"]:
            return state["phase"]
        state = dict(state, phase="running", attempts=state["attempts"]+1, next_at=int(now))
        save_state(state_path, state)
        LOG.info("IMDb refresh attempt %d/%d", state["attempts"], MAX_ATTEMPTS)
        try:
            success = bool(runner(db))
        except (OSError, subprocess.TimeoutExpired):
            success = False
            LOG.warning("IMDb refresh child failed or timed out")
        state = finish(state, clock(), success)
        save_state(state_path, state)
        LOG.info("IMDb refresh result=%s attempts=%d", state["phase"], state["attempts"])
        return state["phase"]


def diagnostics(db):
    try:
        state = read_state(Path(db).parent / "refresh-state.json")
        return {"enabled": True, "schedule": "Mon 04:20 UTC+07", "max_attempts": MAX_ATTEMPTS,
                "retry_seconds": RETRY_SECONDS, **state}
    except (OSError, ValueError):
        return {"enabled": True, "phase": "state_unavailable"}


def start(db):
    def loop():
        while True:
            try:
                tick(db)
            except (OSError, ValueError):
                LOG.warning("IMDb scheduler state unavailable; no refresh attempted")
            except Exception:
                LOG.exception("IMDb scheduler iteration failed")
            time.sleep(POLL)
    threading.Thread(target=loop, name="imdb-refresh", daemon=True).start()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default=os.getenv("EPISODE_RATINGS_PATH", "/data/imdb-ratings.sqlite"))
    parser.add_argument("--run-now", action="store_true", required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    result = tick(args.output, force=True)
    print("Refresh result:", result, flush=True)
    sys.exit(0 if result == "success" else 1)
