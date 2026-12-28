from importlib.resources import files
import json
import os
import sqlite3
import time
import tomllib
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(os.getenv("XDG_DATA_HOME", Path.home()/".local/share"))/"bootscope"
SOCK = Path(os.getenv("XDG_RUNTIME_DIR", ROOT))/"bootscope.sock"
CONFIG = Path(os.getenv("XDG_CONFIG_HOME", Path.home()/".config"))/"bootscope/config.toml"


def now():
    return datetime.now(timezone.utc).isoformat()


def settings():
    opts = dict(adb="adb", serial="", interval=1, runtime=2, timeout=6,
                post=60, boot_timeout=300, quota_mb=1024, coverage=.8,
                threshold_ms=500, threshold_pct=10)
    if CONFIG.exists():
        opts.update(tomllib.loads(CONFIG.read_text()))
    if min(opts["interval"], opts["runtime"]) < .5 or opts["timeout"] <= 0:
        raise ValueError("Invalid sample interval or timeout")
    return opts


def connect():
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(ROOT/"history.db", timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("pragma foreign_keys=on")
    db.execute("pragma journal_mode=wal")
    version = db.execute("pragma user_version").fetchone()[0]
    if version == 0:
        db.executescript(files("bootscope").joinpath("001.sql").read_text())
    elif version != 1:
        raise ValueError("Unsupported database version")
    return db


def create(db, serial, boot, build, mode, opts):
    sid = str(uuid.uuid4())
    db.execute("insert into sessions values(?,?,?,?,?,?,?,?)",
               (sid, serial, boot, build, mode, now(), "PARTIAL", json.dumps(opts)))
    return sid


def state(db, sid, value):
    db.execute("update sessions set state=? where id=?", (value, sid))


def add(db, sid, kind, data):
    db.execute("insert into records(sid,kind,utc,mono,payload) values(?,?,?,?,?)",
               (sid, kind, now(), time.monotonic(), json.dumps(data, allow_nan=False)))


def rows(db, sid, kind, limit=100000):
    result = db.execute("select seq,utc,mono,payload from records where sid=? and kind=? order by seq desc limit ?",
                        (sid, kind, limit)).fetchall()
    return [dict(json.loads(r[3]), ref=r[0], utc=r[1], mono=r[2]) for r in reversed(result)]


def session(db, sid):
    row = db.execute("select * from sessions where id=?", (sid,)).fetchone()
    if not row:
        raise ValueError("Unknown session " + sid)
    return dict(row)
