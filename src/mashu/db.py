"""Database connection and transaction helpers."""

from __future__ import annotations

import os
import pathlib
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


@contextmanager
def transaction(conninfo: str | None = None) -> Iterator[psycopg.Cursor]:
    """Yield a cursor inside one transaction, committing on a clean exit."""
    with connect(conninfo) as conn, conn.transaction(), conn.cursor() as cur:
        yield cur


@contextmanager
def read_only(conninfo: str | None = None) -> Iterator[psycopg.Cursor]:
    """Yield a cursor inside one transaction that PostgreSQL refuses to write in."""
    with connect(conninfo) as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute("SET TRANSACTION READ ONLY")
        yield cur
