"""Values the user sets from the Settings screen, read from the store at each use."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import psycopg

from mashu import config, db, events
from mashu.errors import MashuError


@dataclass(frozen=True)
class Limit:
    default: Callable[[], int]
    low: int
    high: int
    unit: str


_TOKENS = (50, 20000, "tokens")

#: Every delivery limit a person may set. The ranges are the setting table's CHECK.
LIMITS: dict[str, Limit] = {
    "total_capacity": Limit(config.total_capacity, *_TOKENS),
    "memory_capacity": Limit(config.capacity, *_TOKENS),
    "always_capacity": Limit(config.always_capacity, *_TOKENS),
    "topic_capacity": Limit(config.topic_capacity, *_TOKENS),
    "project_capacity": Limit(config.project_capacity, *_TOKENS),
    "card_overflow_capacity": Limit(config.card_overflow_capacity, *_TOKENS),
    "task_card_capacity": Limit(config.task_card_capacity, *_TOKENS),
    "task_detail_capacity": Limit(config.task_detail_capacity, *_TOKENS),
    "temporary_capacity": Limit(config.temporary_capacity, *_TOKENS),
    "content_limit": Limit(config.content_limit, 20, 1000, "chars"),
    "ruling_count": Limit(config.ruling_count, 1, 50, "items"),
    "ruling_chars": Limit(config.ruling_chars, 20, 1000, "chars"),
    "ruling_words_chars": Limit(config.ruling_words_chars, 20, 1000, "chars"),
}

#: (share, whole): the share is delivered inside the whole, so it may not exceed it.
NESTED = (
    ("always_capacity", "memory_capacity"),
    ("memory_capacity", "total_capacity"),
    ("project_capacity", "total_capacity"),
    ("temporary_capacity", "total_capacity"),
    ("task_card_capacity", "project_capacity"),
    ("task_card_capacity", "task_detail_capacity"),
)

#: The shares bootstrap delivers side by side; together they must fit in total_capacity.
SIBLING_SHARES = (
    "memory_capacity",
    "project_capacity",
    "card_overflow_capacity",
    "temporary_capacity",
)


def _stored(cur: psycopg.Cursor) -> dict[str, int]:
    # A store that has not taken the migration yet runs on the defaults.
    if not db.has_table(cur, "setting"):
        return {}
    cur.execute("SELECT name, value FROM setting WHERE name = ANY(%s)", (list(LIMITS),))
    return {row["name"]: row["value"] for row in cur.fetchall()}


def limits(cur: psycopg.Cursor) -> dict[str, int]:
    """Every delivery limit in force: the one set on the Settings screen, else the default."""
    stored = _stored(cur)
    return {name: stored.get(name, limit.default()) for name, limit in LIMITS.items()}


def limit(cur: psycopg.Cursor, name: str) -> int:
    return limits(cur)[name]


def limit_rows(cur: psycopg.Cursor) -> list[dict[str, Any]]:
    """Each limit with its value, default, range, and whether a person set it."""
    stored = _stored(cur)
    return [
        {
            "name": name,
            "value": stored.get(name, limit.default()),
            "default": limit.default(),
            "set": name in stored,
            "low": limit.low,
            "high": limit.high,
            "unit": limit.unit,
        }
        for name, limit in LIMITS.items()
    ]


def set_limits(
    cur: psycopg.Cursor, changes: dict[str, int | None], *, actor: str
) -> dict[str, int]:
    """Set several limits at once; None returns one to its default.

    They are checked together, so a share and the whole it sits in can move in one save.
    The four shares bootstrap delivers beside each other (SIBLING_SHARES) must also add up to
    no more than total_capacity, so a full bootstrap cannot exceed it.
    A limit below what is delivered now is accepted: writes that add to that share are then
    refused, and writes that shrink it still pass (capacity._judge).
    """
    unknown = sorted(set(changes) - set(LIMITS))
    if unknown:
        raise MashuError(f"no such limit: {', '.join(unknown)}")
    problems = [
        f"{name} is {LIMITS[name].low} to {LIMITS[name].high} {LIMITS[name].unit}, not {value}"
        for name, value in changes.items()
        if value is not None and not LIMITS[name].low <= value <= LIMITS[name].high
    ]
    before = limits(cur)
    after = {
        **before,
        **{
            name: LIMITS[name].default() if value is None else value
            for name, value in changes.items()
        },
    }
    problems += [
        f"{share} ({after[share]}) may not exceed {whole} ({after[whole]}), which delivers it"
        for share, whole in NESTED
        if after[share] > after[whole]
    ]
    if set(changes) & {*SIBLING_SHARES, "total_capacity"}:
        shares = sum(after[name] for name in SIBLING_SHARES)
        if shares > after["total_capacity"]:
            parts = ", ".join(f"{name} {after[name]}" for name in SIBLING_SHARES)
            problems.append(
                f"{parts} add up to {shares}, which may not exceed total_capacity "
                f"({after['total_capacity']})"
            )
    if problems:
        raise MashuError("; ".join(problems))
    for name, value in changes.items():
        if value is None:
            cur.execute("DELETE FROM setting WHERE name = %s", (name,))
        else:
            cur.execute(
                """
                INSERT INTO setting (name, value, updated_by)
                VALUES (%s, %s, %s)
                ON CONFLICT (name) DO UPDATE
                SET value = EXCLUDED.value, updated_at = clock_timestamp(),
                    updated_by = EXCLUDED.updated_by
                """,
                (name, value, actor),
            )
        if before[name] != after[name]:
            events.record(
                cur,
                "setting_changed",
                actor,
                detail={"name": name, "from": before[name], "to": after[name]},
            )
    return after


#: Switches a person turns on or off; each is off until they turn it on.
#: `agent_approval`: an agent's quote of the user admits or replaces a rule at once, instead of
#: leaving it in the review queue.
SWITCHES = ("agent_approval",)


def switches(cur: psycopg.Cursor) -> dict[str, bool]:
    """Every switch and whether it is on."""
    if not db.has_table(cur, "setting"):
        return dict.fromkeys(SWITCHES, False)
    cur.execute("SELECT name, value FROM setting WHERE name = ANY(%s)", (list(SWITCHES),))
    stored = {row["name"]: bool(row["value"]) for row in cur.fetchall()}
    return {name: stored.get(name, False) for name in SWITCHES}


def switch(cur: psycopg.Cursor, name: str) -> bool:
    return switches(cur)[name]


def set_switch(cur: psycopg.Cursor, name: str, on: bool, *, actor: str) -> dict[str, bool]:
    if name not in SWITCHES:
        raise MashuError(f"no such switch: {name}")
    before = switch(cur, name)
    cur.execute(
        """
        INSERT INTO setting (name, value, updated_by)
        VALUES (%s, %s, %s)
        ON CONFLICT (name) DO UPDATE
        SET value = EXCLUDED.value, updated_at = clock_timestamp(),
            updated_by = EXCLUDED.updated_by
        """,
        (name, int(on), actor),
    )
    if before != on:
        events.record(
            cur, "setting_changed", actor, detail={"name": name, "from": before, "to": on}
        )
    return switches(cur)
