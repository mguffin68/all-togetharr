"""Alembic migration helpers."""

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine


def alembic_config() -> Config:
    """Build an Alembic Config entirely in code (no alembic.ini needed)."""
    migrations_dir = Path(__file__).resolve().parent.parent / "migrations"
    config = Config()
    config.set_main_option("script_location", str(migrations_dir))
    return config


def _violation_keys(rows) -> Counter:
    """Count foreign_key_check rows by child/parent/fk, ignoring rowid.

    A rebuilt table can renumber rowids, so the same pre-existing violation
    may come back with a different rowid. Counting on (table, parent, fk_id)
    keeps such a violation from looking new, while still noticing when a
    migration adds another violation of a kind that was already present.
    """
    return Counter((row[0], row[2], row[3]) for row in rows)


@contextmanager
def protected_migration(engine: Engine) -> Iterator[Connection]:
    """Yield a connection with a transaction open and foreign keys off.

    On SQLite, ``BEGIN IMMEDIATE`` is issued explicitly before yielding so
    ``CREATE TABLE`` runs inside the transaction (SQLite's own transaction
    handling would otherwise leave a half-made table behind on failure).
    Foreign keys are turned OFF before the transaction starts so a table
    rebuild does not cascade-delete rows in child tables, and a baseline
    ``PRAGMA foreign_key_check`` is captured. When the ``with`` block exits,
    the check is repeated inside the still-open transaction and any violation
    that is new (not in the baseline) raises ``RuntimeError``, rolling the
    whole migration back. The previous ``foreign_keys`` value is restored
    before the connection returns to the pool.
    """
    with engine.connect() as connection:
        cursor = connection.connection.cursor()
        initial_foreign_keys = None
        try:
            # Raw DBAPI cursor: no SQLAlchemy transaction is started, so the
            # pragma takes effect (SQLite ignores it inside a transaction).
            initial_foreign_keys = cursor.execute("PRAGMA foreign_keys").fetchone()[0]
            cursor.execute("PRAGMA foreign_keys=OFF")
            baseline = _violation_keys(cursor.execute("PRAGMA foreign_key_check").fetchall())

            with connection.begin():
                if connection.dialect.name == "sqlite":
                    connection.exec_driver_sql("BEGIN IMMEDIATE")
                yield connection
                after = _violation_keys(
                    connection.execute(text("PRAGMA foreign_key_check")).fetchall()
                )
                new_violations = after - baseline
                if new_violations:
                    tables = sorted(
                        {f"{child} -> {parent}" for child, parent, *_ in new_violations}
                    )
                    raise RuntimeError(
                        "Migration introduced foreign key violations: " + ", ".join(tables)
                    )
        finally:
            if initial_foreign_keys is None:
                cursor.execute("PRAGMA foreign_keys=ON")
            elif initial_foreign_keys:
                cursor.execute("PRAGMA foreign_keys=ON")
            else:
                cursor.execute("PRAGMA foreign_keys=OFF")
            cursor.close()


def run_migrations(engine: Engine) -> None:
    """Upgrade the given engine to the latest migration head."""
    config = alembic_config()

    with protected_migration(engine) as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
