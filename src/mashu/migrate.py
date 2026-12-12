"""Apply pending SQL migrations."""

from __future__ import annotations

import pathlib

import psycopg

from mashu.capacity import LOCK_NAMESPACE
from mashu.db import connect, has_table

#: Advisory lock class, in the namespace capacity.py opened, that one migration run holds.
LOCK_MIGRATE = 6

MIGRATIONS_DIR = pathlib.Path(__file__).resolve().parents[2] / "migrations"

_LEDGER = """
CREATE TABLE IF NOT EXISTS schema_migration (
    filename   TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
)
"""


def migration_files(directory: pathlib.Path | None = None) -> list[pathlib.Path]:
    """Every migration, ordered by filename, which carries the sequence."""
    return sorted((directory or MIGRATIONS_DIR).glob("*.sql"))


def applied_names(cur: psycopg.Cursor) -> set[str]:
    """Filenames recorded as applied, without writing to find out."""
    if not has_table(cur, "schema_migration"):
        return set()
    cur.execute("SELECT filename FROM schema_migration")
    return {row["filename"] for row in cur.fetchall()}


def applied(conn: psycopg.Connection) -> set[str]:
    """Filenames already recorded as applied, creating the ledger if absent."""
    with conn.cursor() as cur:
        cur.execute(_LEDGER)
        return applied_names(cur)


def before_projects(cur: psycopg.Cursor) -> bool:
    """Whether this store predates 0025, which renamed every scope table and column to project.

    Reads that name project columns cannot run against such a store, so the session opening
    reports it behind instead of failing.
    """
    cur.execute("SELECT to_regclass('scope') IS NOT NULL AS before")
    return cur.fetchone()["before"]


def pending(cur: psycopg.Cursor, directory: pathlib.Path | None = None) -> list[str]:
    """The migrations on disk this database has not applied, in order."""
    already = applied_names(cur)
    return [path.name for path in migration_files(directory) if path.name not in already]


def migrate(conninfo: str | None = None, directory: pathlib.Path | None = None) -> list[str]:
    """Apply every pending migration and return the filenames applied.

    Each migration commits on its own, so one that fails leaves those before it applied. The
    lock is taken per transaction rather than per session so that it holds behind a pooler
    that hands each transaction its own server connection.
    """
    done: list[str] = []
    with connect(conninfo) as conn:
        conn.autocommit = True
        with conn.transaction(), conn.cursor() as cur:
            _lock(cur)
            cur.execute(_LEDGER)
            already = applied_names(cur)
        for path in migration_files(directory):
            if path.name in already:
                continue
            with conn.transaction(), conn.cursor() as cur:
                _lock(cur)
                # Another run may have applied it while this one waited for the lock.
                if path.name in applied_names(cur):
                    continue
                cur.execute(path.read_text())
                cur.execute(
                    "INSERT INTO schema_migration (filename) VALUES (%s)",
                    (path.name,),
                )
            done.append(path.name)
    return done


def _lock(cur: psycopg.Cursor) -> None:
    cur.execute("SELECT pg_advisory_xact_lock(%s, %s)", (LOCK_NAMESPACE, LOCK_MIGRATE))


if __name__ == "__main__":
    for name in migrate() or ["(nothing pending)"]:
        print(f"applied: {name}")
