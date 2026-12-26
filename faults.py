import os
import sqlite3
from contextlib import closing


CONTROL_DB_PATH = os.environ.get("CONTROL_DB_PATH", "control.sqlite3")


def active_fault():
    os.makedirs(os.path.dirname(os.path.abspath(CONTROL_DB_PATH)), exist_ok=True)
    with closing(sqlite3.connect(CONTROL_DB_PATH, timeout=5)) as db:
        db.execute("PRAGMA busy_timeout = 5000")
        with db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS control (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            row = db.execute(
                "SELECT value FROM control WHERE key = 'active_fault'"
            ).fetchone()
            return row[0] if row else None


def setting(key, default=None):
    os.makedirs(os.path.dirname(os.path.abspath(CONTROL_DB_PATH)), exist_ok=True)
    with closing(sqlite3.connect(CONTROL_DB_PATH, timeout=5)) as db:
        db.execute("PRAGMA busy_timeout = 5000")
        with db:
            row = db.execute(
                "SELECT value FROM control WHERE key = ?", (key,)
            ).fetchone()
            return row[0] if row else default
