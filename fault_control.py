import os
import sqlite3
import sys
import time
from contextlib import contextmanager

from storage import record_deploy


CONTROL_DB_PATH = os.environ.get("CONTROL_DB_PATH", "control.sqlite3")
FAULTS = {
    "bad-config",
    "memory-leak",
    "slow-query",
    "expired-api-key",
    "bad-deploy",
    "dependency-outage",
}


@contextmanager
def connect():
    os.makedirs(os.path.dirname(os.path.abspath(CONTROL_DB_PATH)), exist_ok=True)
    db = sqlite3.connect(CONTROL_DB_PATH, timeout=5)
    try:
        db.execute("PRAGMA busy_timeout = 5000")
        db.execute(
            "CREATE TABLE IF NOT EXISTS control (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
    finally:
        db.close()


def reset():
    with connect() as db:
        db.execute("DELETE FROM control")
        db.execute(
            "INSERT INTO control (key, value) VALUES ('gateway_upstream_url', ?)",
            (os.environ.get("ORDERS_URL", "http://orders:8001"),),
        )
        db.execute(
            "INSERT INTO control (key, value) VALUES ('api_key_expires_at', ?)",
            (str(time.time() + 86400),),
        )
    print("Fault state reset.")


def inject(name):
    if name not in FAULTS:
        raise ValueError(
            "Unknown fault. Choose one of: " + ", ".join(sorted(FAULTS))
        )
    reset()
    with connect() as db:
        db.execute(
            "INSERT OR REPLACE INTO control (key, value) VALUES ('active_fault', ?)",
            (name,),
        )
        if name == "bad-config":
            db.execute(
                "UPDATE control SET value = ? WHERE key = 'gateway_upstream_url'",
                ("http://orders:8999",),
            )
        elif name == "expired-api-key":
            db.execute(
                "UPDATE control SET value = ? WHERE key = 'api_key_expires_at'",
                (str(time.time() - 60),),
            )
    if name == "bad-deploy":
        from storage import initialize

        initialize()
        record_deploy(
            "orders",
            "orders-1.1",
            "Request validation and state handling update.",
        )
    print("Fault enabled: " + name)


def main(argv):
    if len(argv) == 1 and argv[0] == "reset":
        reset()
        return
    if len(argv) == 2 and argv[0] == "inject":
        inject(argv[1])
        return
    raise ValueError(
        "Usage: fault_control.py inject <fault-name> | fault_control.py reset"
    )


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2)
