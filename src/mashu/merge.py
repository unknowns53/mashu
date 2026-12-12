"""Copy another store's records into this one, for machines that used to keep their own store.

Every record keeps its id, so its history (revisions, evidence, rulings, the ledger) arrives
intact and a second run copies nothing twice. Projects and topics are matched by name: a
source project or topic whose name the target already has becomes that one, and every record
that pointed to it follows. Settings and the migration record stay the target's.

Rows are inserted in an order where whatever a row points to is already there: foreign keys,
plus the ledger rows that a Memory's or nomination's evidence names, which a trigger checks.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

#: Kept from the target: tuning, schema bookkeeping, and used sign-in codes belong to one
#: store, and are not records to carry over.
SKIPPED_TABLES = frozenset({"setting", "schema_migration", "oauth_code_used"})
#: Matched by name rather than copied when the target already has the name.
NAMED_TABLES = {"project": "project_id", "topic": "topic_id"}
#: Columns that point to a project or a topic without a foreign key saying so.
PROJECT_COLUMNS = frozenset({"project_id", "successor_project_id"})
TOPIC_COLUMNS = frozenset({"topic_id", "successor_topic_id"})
#: Topic columns whose row takes that topic's project, in the column named beside them.
TOPIC_HOMES = {
    ("memory", "topic_id"): "project_id",
    ("memory_change", "successor_topic_id"): "successor_project_id",
}
#: uuid[] columns whose elements a trigger requires to exist in another table.
ARRAY_REFERENCES = {("memory", "evidence"): "ledger", ("nomination", "evidence"): "ledger"}
#: An event's id is a per-store sequence, so the same event is recognized by these instead.
EVENT_MATCH = ("event_type", "actor", "created_at")

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class MergeError(Exception):
    """The two stores cannot be merged as they are."""


@dataclass
class Plan:
    """What a merge copies, counted per table, and the names it matched."""

    copy: dict[str, int] = field(default_factory=dict)
    present: dict[str, int] = field(default_factory=dict)
    matched_projects: list[str] = field(default_factory=list)
    matched_topics: list[str] = field(default_factory=list)
    rows: list[tuple[str, dict[str, Any]]] = field(default_factory=list)


def _connect(dsn: str) -> psycopg.Connection:
    return psycopg.connect(dsn, row_factory=dict_row)


def _migrations(cur: Any) -> set[str]:
    cur.execute("SELECT filename FROM schema_migration")
    return {row["filename"] for row in cur.fetchall()}


def _tables(cur: Any) -> list[str]:
    cur.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename")
    return [row["tablename"] for row in cur.fetchall() if row["tablename"] not in SKIPPED_TABLES]


def _primary_keys(cur: Any) -> dict[str, list[str]]:
    cur.execute(
        """
        SELECT c.conrelid::regclass::text AS tbl, a.attname AS col, k.ord
        FROM pg_constraint c
        CROSS JOIN LATERAL unnest(c.conkey) WITH ORDINALITY AS k(attnum, ord)
        JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum
        WHERE c.contype = 'p' AND c.connamespace = 'public'::regnamespace
        ORDER BY 1, 3
        """
    )
    keys: dict[str, list[str]] = defaultdict(list)
    for row in cur.fetchall():
        keys[row["tbl"]].append(row["col"])
    return keys


def _foreign_keys(cur: Any) -> list[tuple[str, list[str], str, list[str]]]:
    cur.execute(
        """
        SELECT c.oid, c.conrelid::regclass::text AS tbl, c.confrelid::regclass::text AS ref,
               a.attname AS col, r.attname AS refcol, k.ord
        FROM pg_constraint c
        CROSS JOIN LATERAL unnest(c.conkey, c.confkey) WITH ORDINALITY AS k(attnum, refnum, ord)
        JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum
        JOIN pg_attribute r ON r.attrelid = c.confrelid AND r.attnum = k.refnum
        WHERE c.contype = 'f' AND c.connamespace = 'public'::regnamespace
        ORDER BY c.oid, k.ord
        """
    )
    grouped: dict[int, tuple[str, list[str], str, list[str]]] = {}
    for row in cur.fetchall():
        entry = grouped.setdefault(row["oid"], (row["tbl"], [], row["ref"], []))
        entry[1].append(row["col"])
        entry[3].append(row["refcol"])
    return list(grouped.values())


def _identity_columns(cur: Any) -> dict[str, set[str]]:
    cur.execute(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND is_identity = 'YES'"
    )
    found: dict[str, set[str]] = defaultdict(set)
    for row in cur.fetchall():
        found[row["table_name"]].add(row["column_name"])
    return found


def _rows(cur: Any, table: str) -> list[dict[str, Any]]:
    cur.execute(sql.SQL("SELECT * FROM {}").format(sql.Identifier(table)))
    return cur.fetchall()


def _names(cur: Any, table: str, key: str) -> dict[str, Any]:
    cur.execute(
        sql.SQL("SELECT name, {} AS id FROM {}").format(sql.Identifier(key), sql.Identifier(table))
    )
    return {row["name"]: row["id"] for row in cur.fetchall()}


def _when(row: dict[str, Any]) -> datetime:
    value = row.get("created_at") or row.get("proposed_at") or row.get("recorded_at")
    return value if isinstance(value, datetime) else EPOCH


def plan(source_dsn: str, target_dsn: str) -> Plan:
    """Read both stores and decide what to copy, without writing anything."""
    with _connect(source_dsn) as source, _connect(target_dsn) as target:
        scur, tcur = source.cursor(), target.cursor()
        missing = _migrations(scur) ^ _migrations(tcur)
        if missing:
            raise MergeError(
                "the stores are at different schema versions (differ in "
                + ", ".join(sorted(missing))
                + "); run 'mashu admin migrate' on both first"
            )
        tables = _tables(scur)
        keys = _primary_keys(scur)
        identity = _identity_columns(scur)
        foreign = _foreign_keys(scur)

        result = Plan()
        remap: dict[str, dict[Any, Any]] = {"project": {}, "topic": {}}
        matched: set[tuple[str, Any]] = set()
        for table, key in NAMED_TABLES.items():
            theirs = _names(tcur, table, key)
            for row in _rows(scur, table):
                existing = theirs.get(row["name"])
                if existing is not None:
                    remap[table][row[key]] = existing
                    if existing != row[key]:
                        matched.add((table, row[key]))
                        names = (
                            result.matched_projects if table == "project" else result.matched_topics
                        )
                        names.append(row["name"])

        # A matched topic may be listed in another project in the target than in the source.
        tcur.execute("SELECT topic_id, project_id FROM topic")
        topic_projects = {row["topic_id"]: row["project_id"] for row in tcur.fetchall()}

        def mapped(table: str, row: dict[str, Any]) -> dict[str, Any]:
            out = dict(row)
            for column, value in row.items():
                if value is None:
                    continue
                if column in PROJECT_COLUMNS and table != "project":
                    out[column] = remap["project"].get(value, value)
                elif column in TOPIC_COLUMNS and table != "topic":
                    out[column] = remap["topic"].get(value, value)
            for (owner, column), home in TOPIC_HOMES.items():
                if owner == table and row.get(column) in remap["topic"]:
                    out[home] = topic_projects[remap["topic"][row[column]]]
            for column in identity.get(table, ()):
                out.pop(column, None)
            return out

        nodes: dict[tuple[str, tuple], dict[str, Any]] = {}
        for table in tables:
            pk = keys.get(table)
            if not pk:
                raise MergeError(
                    f"table {table} has no primary key, so a rerun could copy it twice"
                )
            # The target's keys are read once per table: a query per source row costs a round
            # trip each, which against a hosted store is most of the run.
            match = EVENT_MATCH if table == "event_log" else pk
            tcur.execute(
                sql.SQL("SELECT {} FROM {}").format(
                    sql.SQL(", ").join(sql.Identifier(c) for c in match), sql.Identifier(table)
                )
            )
            theirs_keys = {tuple(r[c] for c in match) for r in tcur.fetchall()}
            present = 0
            for row in _rows(scur, table):
                ident = tuple(row[column] for column in pk)
                if table in NAMED_TABLES and (table, row[pk[0]]) in matched:
                    continue
                if table == "event_log":
                    key = tuple(row[c] for c in match)
                else:
                    target_row = mapped(table, row)
                    key = tuple(target_row.get(c, row[c]) for c in pk)
                if key in theirs_keys:
                    present += 1
                    continue
                nodes[(table, ident)] = row
            result.present[table] = present

        # Edges: a row waits for every row it points to that this merge also copies. A foreign
        # key may name columns other than the primary key (memory_change names a revision by
        # (memory_id, revision_id)), so rows are looked up by the referenced columns.
        waits: dict[tuple[str, tuple], set[tuple[str, tuple]]] = defaultdict(set)
        by_columns: dict[tuple[str, tuple[str, ...]], dict[tuple, tuple[str, tuple]]] = {}

        def lookup(ref: str, refcols: list[str]) -> dict[tuple, tuple[str, tuple]]:
            index_key = (ref, tuple(refcols))
            if index_key not in by_columns:
                by_columns[index_key] = {
                    tuple(row[c] for c in refcols): node
                    for node, row in nodes.items()
                    if node[0] == ref
                }
            return by_columns[index_key]

        for (table, ident), row in nodes.items():
            for owner, columns, ref, refcols in foreign:
                if owner != table:
                    continue
                values = tuple(row[column] for column in columns)
                if any(value is None for value in values):
                    continue
                target = lookup(ref, refcols).get(values)
                if target is not None and target != (table, ident):
                    waits[(table, ident)].add(target)
            for (owner, column), ref in ARRAY_REFERENCES.items():
                if owner == table:
                    for value in row.get(column) or ():
                        target = (ref, (value,))
                        if target in nodes:
                            waits[(table, ident)].add(target)

        ordered: list[tuple[str, tuple]] = []
        pending = dict(nodes)
        done: set[tuple[str, tuple]] = set()
        while pending:
            ready = [node for node in pending if waits[node] <= done]
            if not ready:
                raise MergeError(f"{len(pending)} rows point to each other in a cycle")
            ready.sort(key=lambda node: (_when(pending[node]), node[0], str(node[1])))
            for node in ready:
                ordered.append(node)
                done.add(node)
                del pending[node]

        counts: dict[str, int] = defaultdict(int)
        for table, ident in ordered:
            result.rows.append((table, mapped(table, nodes[(table, ident)])))
            counts[table] += 1
        result.copy = dict(sorted(counts.items()))
        return result


def apply(target_dsn: str, rows: Iterable[tuple[str, dict[str, Any]]]) -> int:
    """Insert the planned rows in one transaction, so a failure leaves the target untouched."""
    written = 0
    with _connect(target_dsn) as target, target.transaction(), target.cursor() as cur:
        jsonb = _jsonb_columns(cur)
        for table, row in rows:
            columns = list(row)
            values = [
                Jsonb(row[c]) if c in jsonb.get(table, ()) and row[c] is not None else row[c]
                for c in columns
            ]
            cur.execute(
                sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                    sql.Identifier(table),
                    sql.SQL(", ").join(sql.Identifier(c) for c in columns),
                    sql.SQL(", ").join(sql.Placeholder() for _ in columns),
                ),
                values,
            )
            written += 1
    return written


def _jsonb_columns(cur: Any) -> dict[str, set[str]]:
    cur.execute(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND data_type IN ('json', 'jsonb')"
    )
    found: dict[str, set[str]] = defaultdict(set)
    for row in cur.fetchall():
        found[row["table_name"]].add(row["column_name"])
    return found
