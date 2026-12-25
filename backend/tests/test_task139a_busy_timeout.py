"""Task 139a: every SQLite connection gets PRAGMA busy_timeout=30000."""

import sqlite3
import threading
import time

from all_togetharr.platform.db import SQLITE_BUSY_TIMEOUT_MS, create_db_engine


def pragma(connection, name):
    return connection.exec_driver_sql(f"PRAGMA {name}").scalar()


def test_busy_timeout_is_30_seconds(settings):
    engine = create_db_engine(settings)
    with engine.connect() as c:
        assert pragma(c, "busy_timeout") == 30000
    engine.dispose()


def test_busy_timeout_on_every_pooled_connection(settings):
    engine = create_db_engine(settings)
    with engine.connect() as a, engine.connect() as b:
        assert pragma(a, "busy_timeout") == 30000
        assert pragma(b, "busy_timeout") == 30000
    engine.dispose()


def test_constant_matches():
    assert SQLITE_BUSY_TIMEOUT_MS == 30000


def test_writer_waits_instead_of_failing(settings):
    engine = create_db_engine(settings)
    db_path = engine.url.database
    with engine.begin() as c:
        c.exec_driver_sql("CREATE TABLE t(x)")

    holder = sqlite3.connect(db_path, timeout=0, isolation_level=None, check_same_thread=False)
    holder.execute("BEGIN IMMEDIATE")
    timer = threading.Timer(1.0, lambda: holder.execute("COMMIT"))
    timer.start()
    try:
        started = time.monotonic()
        with engine.begin() as c:
            c.exec_driver_sql("INSERT INTO t VALUES (1)")
        elapsed = time.monotonic() - started
        assert elapsed >= 0.8
    finally:
        timer.cancel()
        timer.join()
        holder.close()
        engine.dispose()
