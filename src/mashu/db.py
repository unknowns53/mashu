"""Database connection and transaction helpers."""

from __future__ import annotations

import os
import pathlib
import threading
import time
import weakref
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row

DEFAULT_DSN = "dbname=mashu"
DSN_ENV_VAR = "MASHU_DATABASE_URL"
DSN_FILE_ENV_VAR = "MASHU_DATABASE_URL_FILE"


def dsn_file() -> pathlib.Path:
    """Where a machine keeps its connection string when no environment carries it.

    The desktop app, hooks, and MCP clients each start mashu with their own environment, so
    one file reaches every one of them when the store moves off this machine.
    """
    named = os.environ.get(DSN_FILE_ENV_VAR)
    return pathlib.Path(named) if named else pathlib.Path.home() / ".config/mashu/database-url"


def dsn() -> str:
    """The connection string: the environment, else the machine's file, else the local default.

    An environment that names only the default (`dbname=mashu`, as the README's MCP
    registration used to) yields to the file, so a machine whose store moved needs no
    client registered again.
    """
    named = (os.environ.get(DSN_ENV_VAR) or "").strip()
    if named and named != DEFAULT_DSN:
        return named
    try:
        stored = dsn_file().read_text(encoding="utf-8").strip()
    except OSError:
        stored = ""
    return stored or DEFAULT_DSN


def connect(conninfo: str | None = None) -> psycopg.Connection:
    """Open a connection whose rows come back as dictionaries."""
    return psycopg.connect(conninfo or dsn(), row_factory=dict_row)


class KeptConnection:
    """One connection a long-lived process opens once and runs every transaction on.

    Opening a connection to a store across the network costs a TLS and authentication
    handshake of several round trips, more than most requests themselves. A hosted store such
    as Neon closes connections it has left idle, so one unused for a while is checked first
    and opened again when it is gone; a change of the connection string opens a new one too.
    """

    #: Seconds unused after which the connection is checked before the next transaction.
    IDLE_CHECK = 60.0

    def __init__(self, conninfo: str | None = None) -> None:
        self._conninfo = conninfo
        self._conn: psycopg.Connection | None = None
        self._target = ""
        self._used = 0.0
        self._lock = threading.RLock()

    def _live(self) -> psycopg.Connection:
        target = self._conninfo or dsn()
        conn = self._conn
        if conn is not None and (conn.closed or conn.broken or target != self._target):
            conn.close()
            conn = None
        if conn is not None and time.monotonic() - self._used > self.IDLE_CHECK:
            try:
                conn.execute("SELECT 1")
            except psycopg.OperationalError:
                conn.close()
                conn = None
        if conn is None:
            # Reads then run as single statements PostgreSQL refuses to write in, with no BEGIN
            # and COMMIT of their own: two round trips each against a distant store. A write
            # opens its transaction as READ WRITE. Set at startup, it costs no round trip.
            given = conninfo_to_dict(target).get("options") or ""
            conn = psycopg.connect(
                target,
                row_factory=dict_row,
                autocommit=True,
                options=f"{given} -c default_transaction_read_only=on".strip(),
            )
            self._conn, self._target = conn, target
            _kept_tables[conn] = _store_tables.setdefault(target, set())
        return conn

    @contextmanager
    def transaction(self, *, read_only: bool = False) -> Iterator[psycopg.Cursor]:
        """A transaction, or for a read, statements that each see the store as it is then."""
        with self._lock:
            conn = self._live()
            conn.read_only = False
            try:
                if read_only:
                    with conn.cursor() as cur:
                        yield cur
                else:
                    with conn.transaction(), conn.cursor() as cur:
                        yield cur
            finally:
                self._used = time.monotonic()

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None


#: Tables seen present in each store by kept connections. A table is not dropped from a store
#: in use, so kept connections to it ask once, and a connection opened again after the store
#: dropped the last one does not ask again. Any other connection asks every time, as tests
#: drop tables to stand in for a store whose migration is pending.
_store_tables: dict[str, set[str]] = {}
_kept_tables: weakref.WeakKeyDictionary[psycopg.Connection, set[str]] = weakref.WeakKeyDictionary()


def has_table(cur: psycopg.Cursor, name: str) -> bool:
    """Whether the store has this table yet: one built before its migration answers without it."""
    seen = _kept_tables.get(cur.connection)
    if seen is not None and name in seen:
        return True
    cur.execute("SELECT to_regclass(%s) IS NOT NULL AS present", (name,))
    present = bool(cur.fetchone()["present"])
    if present and seen is not None:
        seen.add(name)
    return present


def fetch_each(
    cur: psycopg.Cursor, queries: Sequence[str | tuple[str, Any]]
) -> list[list[dict[str, Any]]]:
    """The rows of several independent queries, sent together in one round trip."""
    conn = cur.connection
    cursors = [conn.cursor(row_factory=dict_row) for _ in queries]
    try:
        with conn.pipeline():
            for each, query in zip(cursors, queries, strict=True):
                if isinstance(query, tuple):
                    each.execute(*query)
                else:
                    each.execute(query)
        return [each.fetchall() for each in cursors]
    finally:
        for each in cursors:
            each.close()


#: The connection this process keeps, once `keep_connection` has been called.
_kept: KeptConnection | None = None


def keep_connection() -> KeptConnection:
    """Run this process's transactions on one kept connection from now on.

    For long-lived processes that serve many requests, such as `mashu serve`. A transaction
    given an explicit connection string still opens a connection of its own.
    """
    global _kept
    if _kept is None:
        _kept = KeptConnection()
    return _kept


@contextmanager
def transaction(conninfo: str | None = None) -> Iterator[psycopg.Cursor]:
    """Yield a cursor inside one transaction, committing on a clean exit."""
    if _kept is not None and conninfo is None:
        with _kept.transaction() as cur:
            yield cur
        return
    with connect(conninfo) as conn, conn.transaction(), conn.cursor() as cur:
        yield cur


@contextmanager
def read_only(conninfo: str | None = None) -> Iterator[psycopg.Cursor]:
    """Yield a cursor inside one transaction that PostgreSQL refuses to write in."""
    if _kept is not None and conninfo is None:
        with _kept.transaction(read_only=True) as cur:
            yield cur
        return
    with connect(conninfo) as conn:
        conn.read_only = True
        with conn.transaction(), conn.cursor() as cur:
            yield cur
