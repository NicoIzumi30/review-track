import os
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

DB_PATH = Path(os.getenv("DB_PATH", "data/tracker.sqlite3"))


def now():
    return int(datetime.now(UTC).timestamp())


@contextmanager
def db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init():
    with db() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript("""
        CREATE TABLE IF NOT EXISTS stores (
          id INTEGER PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL,
          interval_minutes INTEGER NOT NULL CHECK(interval_minutes BETWEEN 5 AND 43200),
          enabled INTEGER NOT NULL DEFAULT 1, created_at INTEGER NOT NULL,
          next_run INTEGER NOT NULL, forced INTEGER NOT NULL DEFAULT 0,
          status TEXT NOT NULL DEFAULT 'pending', last_error TEXT,
          last_attempt INTEGER, revision INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS snapshots (
          id INTEGER PRIMARY KEY, store_id INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
          captured_at INTEGER NOT NULL, rating REAL NOT NULL, review_count INTEGER NOT NULL,
          source_name TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS snapshots_store_time ON snapshots(store_id,captured_at,id);
        CREATE TABLE IF NOT EXISTS runs (
          id INTEGER PRIMARY KEY, store_id INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
          started_at INTEGER NOT NULL, finished_at INTEGER NOT NULL, status TEXT NOT NULL, message TEXT
        );
        CREATE INDEX IF NOT EXISTS runs_store_time ON runs(store_id,id);
        """)
        c.execute(
            "UPDATE stores SET status='interrupted', last_error='Proses sebelumnya terhenti.', next_run=? WHERE status='running'",
            (now() + 60,),
        )


def claim():
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute(
            """SELECT * FROM stores WHERE status!='running'
          AND (forced=1 OR (enabled=1 AND next_run<=?))
          ORDER BY forced DESC,next_run,id LIMIT 1""",
            (now(),),
        ).fetchone()
        if not row:
            return None
        c.execute(
            "UPDATE stores SET status='running', forced=0, last_attempt=? WHERE id=?",
            (now(), row["id"]),
        )
        return dict(row)


def finish(store, result=None, error=None, blocked=False):
    end = now()
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT * FROM stores WHERE id=?", (store["id"],)).fetchone()
        if not row or row["revision"] != store["revision"]:
            return
        if result is not None:
            c.execute(
                "INSERT INTO snapshots(store_id,captured_at,rating,review_count,source_name) VALUES(?,?,?,?,?)",
                (row["id"], end, result.rating, result.review_count, result.name),
            )
        state = "success" if result is not None else "blocked" if blocked else "error"
        c.execute(
            "INSERT INTO runs(store_id,started_at,finished_at,status,message) VALUES(?,?,?,?,?)",
            (row["id"], row["last_attempt"], end, state, error),
        )
        c.execute(
            "UPDATE stores SET status=?,last_error=?,next_run=?,enabled=? WHERE id=?",
            (
                state,
                error,
                end + row["interval_minutes"] * 60,
                0 if blocked else row["enabled"],
                row["id"],
            ),
        )


def summaries():
    with db() as c:
        rows = c.execute("""SELECT s.*,
          (SELECT review_count FROM snapshots WHERE store_id=s.id ORDER BY captured_at DESC,id DESC LIMIT 1) AS review_count,
          (SELECT rating FROM snapshots WHERE store_id=s.id ORDER BY captured_at DESC,id DESC LIMIT 1) AS rating,
          (SELECT captured_at FROM snapshots WHERE store_id=s.id ORDER BY captured_at DESC,id DESC LIMIT 1) AS last_sync,
          (SELECT review_count FROM snapshots WHERE store_id=s.id ORDER BY captured_at,id LIMIT 1) AS baseline_count,
          (SELECT captured_at FROM snapshots WHERE store_id=s.id ORDER BY captured_at,id LIMIT 1) AS baseline_at
          FROM stores s ORDER BY s.id DESC""").fetchall()
        return [dict(r) for r in rows]
