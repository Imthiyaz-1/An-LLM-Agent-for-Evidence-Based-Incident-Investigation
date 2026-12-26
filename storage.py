import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager


DB_PATH = os.environ.get("DB_PATH", "telemetry.sqlite3")


@contextmanager
def connect():
    os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=5)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout = 5000")
        db.execute("PRAGMA journal_mode = WAL")
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
    finally:
        db.close()


def initialize():
    with connect() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS events (
                id TEXT PRIMARY KEY,
                timestamp REAL NOT NULL,
                service TEXT NOT NULL,
                level TEXT NOT NULL,
                message TEXT NOT NULL,
                attributes_json TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS events_timestamp_idx ON events(timestamp);
            CREATE INDEX IF NOT EXISTS events_service_idx ON events(service);

            CREATE TABLE IF NOT EXISTS metrics (
                id TEXT PRIMARY KEY,
                timestamp REAL NOT NULL,
                service TEXT NOT NULL,
                name TEXT NOT NULL,
                value REAL NOT NULL,
                unit TEXT NOT NULL,
                labels_json TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS metrics_lookup_idx
                ON metrics(timestamp, service, name);

            CREATE TABLE IF NOT EXISTS deploy_history (
                id TEXT PRIMARY KEY,
                timestamp REAL NOT NULL,
                service TEXT NOT NULL,
                revision TEXT NOT NULL,
                summary TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS deploy_timestamp_idx
                ON deploy_history(timestamp);

            CREATE TABLE IF NOT EXISTS orders (
                id TEXT PRIMARY KEY,
                created_at REAL NOT NULL,
                amount REAL NOT NULL,
                status TEXT NOT NULL
            );
            """
        )
        for service, revision, summary in (
            ("api-gateway", "gateway-1.0", "Initial request routing release."),
            ("orders", "orders-1.0", "Initial order processing release."),
            ("payments", "payments-1.0", "Initial payment processing release."),
        ):
            db.execute(
                """
                INSERT OR IGNORE INTO deploy_history
                    (id, timestamp, service, revision, summary)
                VALUES (?, ?, ?, ?, ?)
                """,
                ("initial-" + service, time.time(), service, revision, summary),
            )


def event(service, level, message, attributes=None):
    with connect() as db:
        db.execute(
            """
            INSERT INTO events (id, timestamp, service, level, message, attributes_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()),
                time.time(),
                service,
                level,
                message,
                json.dumps(attributes or {}, sort_keys=True),
            ),
        )


def metric(service, name, value, unit, labels=None):
    with connect() as db:
        db.execute(
            """
            INSERT INTO metrics (id, timestamp, service, name, value, unit, labels_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()),
                time.time(),
                service,
                name,
                float(value),
                unit,
                json.dumps(labels or {}, sort_keys=True),
            ),
        )


def record_deploy(service, revision, summary):
    with connect() as db:
        db.execute(
            """
            INSERT INTO deploy_history (id, timestamp, service, revision, summary)
            VALUES (?, ?, ?, ?, ?)
            """,
            (str(uuid.uuid4()), time.time(), service, revision, summary),
        )
