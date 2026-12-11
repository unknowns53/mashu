"""Database connection and transaction helpers."""

from __future__ import annotations

import os
import pathlib
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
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
            conn = psycopg.connect(target, row_factory=dict_row, autocommit=True)
            self._conn, self._target = conn, target
        return conn

    @contextmanager
    def transaction(self, *, read_only: bool = False) -> Iterator[psycopg.Cursor]:
        with self._lock:
            conn = self._live()
            try:
                with conn.transaction(), conn.cursor() as cur:
                    if read_only:
                        cur.execute("SET TRANSACTION READ ONLY")
                    yield cur
            finally:
                self._used = time.monotonic()

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None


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
    with connect(conninfo) as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute("SET TRANSACTION READ ONLY")
        yield cur
