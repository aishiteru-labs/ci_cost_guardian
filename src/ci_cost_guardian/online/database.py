"""SQLite queue with atomic claims. Only the configured GitHub owner can log in."""

import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

DDL = """
CREATE TABLE IF NOT EXISTS owner(singleton INTEGER PRIMARY KEY CHECK(singleton=1), uid TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pending(id TEXT PRIMARY KEY,state TEXT,verifier TEXT,expires INTEGER);
CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY,cipher TEXT,expires INTEGER);
CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, session TEXT,repo TEXT, state TEXT,
        created INTEGER, updated INTEGER, report TEXT);
CREATE TABLE IF NOT EXISTS billing(job INTEGER, account TEXT,organization TEXT,repository TEXT,
 billing_period TEXT,date TEXT,product TEXT,sku TEXT,unit_type TEXT,quantity TEXT,price_per_unit TEXT,
 gross_amount TEXT,discount_amount TEXT,net_amount TEXT,collected_at TEXT,source TEXT,permissions TEXT,
 data_status TEXT);
CREATE INDEX IF NOT EXISTS by_repo ON billing(repository,date);
"""


@contextmanager
def connect():
    path = Path(os.environ["CCG_DB"])
    if (
        not path.is_absolute()
        or path.is_symlink()
        or (path.exists() and (path.stat().st_nlink != 1 or not path.is_file()))
        or path.parent.stat().st_mode & 0o077
        or path.parent.stat().st_uid != os.getuid()
    ):
        raise PermissionError("Use a private directory")
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    try:
        db.executescript(DDL)
        with db:
            uid = os.environ["CCG_OWNER_ID"]
            if not uid.isdecimal():
                raise PermissionError
            db.execute("INSERT OR IGNORE INTO owner VALUES(1,?)", (uid,))
            if db.execute("SELECT uid FROM owner").fetchone()[0] != uid:
                raise PermissionError
            now = int(time.time())
            db.execute("DELETE FROM pending WHERE expires<=?", (now,))
            db.execute("DELETE FROM sessions WHERE expires<=?", (now,))
            db.execute(
                "UPDATE jobs SET state='expired' WHERE state='queued' AND session NOT IN (SELECT id FROM sessions)"
            )
            db.execute(
                "UPDATE jobs SET state='failed' WHERE state='running' AND updated<?", (now - 3600,)
            )
        with db:
            yield db
    finally:
        db.close()


def enqueue(db, sid, repo):
    now = int(time.time())
    db.execute("BEGIN IMMEDIATE")
    if (
        db.execute("SELECT count(*) FROM jobs WHERE state IN ('queued','running')").fetchone()[0]
        >= 5
    ):
        raise ValueError
    db.execute(
        "INSERT INTO jobs(session,repo,state,created,updated) VALUES(?,?,'queued',?,?)",
        (sid, repo, now, now),
    )


def claim():
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        job = db.execute("""SELECT jobs.id,repo,cipher FROM jobs JOIN sessions ON sessions.id=jobs.session
                          WHERE state='queued' ORDER BY jobs.id LIMIT 1""").fetchone()
        if job:
            db.execute(
                "UPDATE jobs SET state='running', updated=? WHERE id=?",
                (int(time.time()), job["id"]),
            )
        return job


def finish(job, report):
    with connect() as db:
        data = json.dumps(report, allow_nan=False) if report else None
        changed = db.execute(
            """UPDATE jobs SET state=?,updated=?,report=? WHERE id=? AND state='running'""",
            ("done" if report else "failed", int(time.time()), data, job["id"]),
        )
        if not changed.rowcount or not report:
            return
        for item in report["items"]:
            db.execute(
                """INSERT INTO billing VALUES(:job,:account,:organization,:repository,:billing_period,
                :date,:product,:sku,:unit_type,:quantity,:price_per_unit,:gross_amount,:discount_amount,
                :net_amount,:collected_at,:source,:permissions,:data_status)""",
                dict(item, job=job["id"]),
            )


def _snapshot(raw):
    if not raw:
        return None
    from ..ledger import mark_stale

    return mark_stale(json.loads(raw))


def recent(db):
    return [
        {
            "id": row["id"],
            "repository": row["repo"],
            "state": row["state"],
            "created": row["created"],
            "report": _snapshot(row["report"]),
        }
        for row in db.execute(
            "SELECT id,repo,state,created,report FROM jobs ORDER BY id DESC LIMIT 12"
        )
    ]
