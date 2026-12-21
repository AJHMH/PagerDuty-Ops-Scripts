"""The Run store's SQLite engine (the tests' database) journals in WAL mode and waits
for locks, so the service's threads and the request handlers don't fail each other with
"database is locked" on a slow runner."""

from sqlalchemy import text

from pagerduty_ops_ui.store import SQLITE_BUSY_SECONDS, make_engine


def test_sqlite_uses_wal_and_a_long_busy_timeout(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'runs.db'}")
    with engine.connect() as connection:
        assert connection.execute(text("PRAGMA journal_mode")).scalar() == "wal"
        assert connection.execute(text("PRAGMA busy_timeout")).scalar() == (
            SQLITE_BUSY_SECONDS * 1000)
    engine.dispose()


def test_a_read_does_not_wait_on_an_open_write(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'runs.db'}")
    with engine.begin() as setup:
        setup.execute(text("CREATE TABLE t (a INTEGER)"))
        setup.execute(text("INSERT INTO t VALUES (1)"))
    with engine.connect() as writer, engine.connect() as reader:
        writer.execute(text("BEGIN EXCLUSIVE"))
        writer.execute(text("UPDATE t SET a = 2"))
        writer.connection.dbapi_connection.execute("PRAGMA busy_timeout = 0")
        reader.connection.dbapi_connection.execute("PRAGMA busy_timeout = 0")
        assert reader.execute(text("SELECT a FROM t")).scalar() == 1
        writer.rollback()
    engine.dispose()
