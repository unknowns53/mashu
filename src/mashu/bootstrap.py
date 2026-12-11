"""Build the session payload from active memories, task state, and temporary context."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg

from mashu import (
    events,
    memories,
    migrate,
    nominations,
    settings,
    tasks,
    temporary,
    topics,
)
from mashu.tokens import pushed_cost

TASK_DETAIL_INSTRUCTION = (
    "Before continuing any active task, call task_get with its full task_id; "
    "bootstrap carries an index card, not the full current state."
)

UNSEATED_INSTRUCTION = (
    "These active tasks are older than the cards above and are named only; call task_get "
    "with one's id before continuing it, and task_search finds the rest."
)

#: A client that starts the server outside every project folder, such as a chat gateway, gets
#: no project from its folder; this tells it how to ask for one.
UNMATCHED_INSTRUCTION = (
    "This session's folder belongs to no project, so no project rules or task cards were "
    "delivered. If the work belongs to a project, call session_bootstrap with `project` "
    "(project_list names them). Naming it there does not carry over: the other tools that "
    "take `project` fall back to the same folder, so pass it to them as well."
)


def _unseated_lines(rows: list[dict[str, Any]], share: int) -> tuple[list[dict[str, Any]], int]:
    """Name as many cardless tasks as the overflow share holds, and count the rest."""
    named: list[dict[str, Any]] = []
    budget = share - pushed_cost([UNSEATED_INSTRUCTION])
    for row in rows:
        line = {
            "task": str(row["task_id"])[:8],
            "task_id": row["task_id"],
            "name": row["name"],
            "last_activity": row["last_activity_at"].date(),
        }
        if pushed_cost([_unseated_text(r) for r in [*named, line]]) > budget:
            break
        named.append(line)
    return named, len(rows) - len(named)


def _unseated_text(line: dict[str, Any]) -> str:
    return f"{line['task']} {line['name']} ({line['last_activity']:%Y-%m-%d})"


def active_states(cur: psycopg.Cursor, project_id: UUID | None = None) -> list[dict[str, Any]]:
    """The active tasks whose state this session is entitled to, in a fixed order."""
    cur.execute(
        "SELECT to_regclass('task') IS NOT NULL AS tasks, "
        "to_regclass('task_close_proposal') IS NOT NULL AS proposals, "
        "to_regclass('ruling') IS NOT NULL AS rulings, "
        "to_regclass('ruling_settlement') IS NOT NULL "
        "AND to_regclass('ruling_supersession') IS NOT NULL AS ruling_outcomes"
    )
    available = cur.fetchone()
    if not available["tasks"]:
        return []
    rows = tasks.task_list(
        cur,
        activity="active",
        include_proposals=available["proposals"],
        include_rulings=available["rulings"],
        include_ruling_outcomes=available["ruling_outcomes"],
    )
    # A task reaches only the sessions of its own project; an unrouted session receives none.
    if project_id is None:
        return []
    return [row for row in rows if row["task"]["project_id"] == project_id]


def _behind_projects(
    cur: psycopg.Cursor, *, actor: str, ceiling: int, record_events: bool = True
) -> dict[str, Any]:
    """An empty opening that names the pending migrations, for a store that predates projects."""
    schema_pending = migrate.pending(cur)
    if record_events:
        events.record(cur, "bootstrap_schema_behind", actor, detail={"pending": schema_pending})
    return {
        "always": [],
        "project_rules": [],
        "topics": [],
        "topic_instruction": None,
        "project": None,
        "routed": False,
        "project_instruction": None,
        "states": [],
        "task_instruction": None,
        "unseated": [],
        "unseated_more": 0,
        "unseated_instruction": None,
        "temporary": [],
        "pending": 0,
        "memory_tokens": 0,
        "topic_tokens": 0,
        "card_tokens": 0,
        "project_tokens": 0,
        "temporary_tokens": 0,
        "tokens": 0,
        "capacity": ceiling,
        "over_budget": False,
        "schema_pending": schema_pending,
    }


def session_bootstrap(
    cur: psycopg.Cursor,
    *,
    actor: str,
    project_id: UUID | None = None,
    project_name: str | None = None,
    routed: bool = False,
    record_events: bool = True,
    include_ids: bool = False,
) -> dict[str, Any]:
    """Everything a session in this project is told, and what it cost to tell it."""
    limits = settings.limits(cur)
    if migrate.before_projects(cur):
        return _behind_projects(
            cur, actor=actor, ceiling=limits["total_capacity"], record_events=record_events
        )
    always = memories.always_memories(cur)
    project_rules = (
        memories.project_push_memories(cur, project_id) if project_id is not None else []
    )
    index = topics.session_index(cur, project_id)
    states = active_states(cur, project_id)
    contexts = temporary.active_temporary(cur, project_id=project_id)

    cur.execute(f"SELECT count(*) AS n FROM nomination n WHERE {nominations.QUEUED}")
    pending = cur.fetchone()["n"]

    # Where the schema stands, delivered rather than looked up.
    schema_pending = migrate.pending(cur)

    # Counted apart because they are refused apart (project-state 8).
    # Topic lines sit in the Memory seats.
    topic_tokens = pushed_cost([row["line"] for row in index])
    memory_tokens = pushed_cost([row["content"] for row in always + project_rules]) + topic_tokens
    costed = [
        {
            "task_id": row["task"]["task_id"],
            "name": row["task"]["name"],
            "last_activity_at": row["task"]["last_activity_at"],
            "tokens": tasks.card_cost(row["task"]["name"], row["state"]),
            "row": row,
        }
        for row in states
    ]
    seated, unseated = tasks.seat_cards(costed, limits["project_capacity"])
    state_rows = [
        {
            "task": str(card["task_id"])[:8],
            "task_id": card["task_id"],
            "heading": card["row"]["heading"],
            "content": tasks.card_text(card["name"], card["row"]["state"]),
        }
        for card in seated
    ]
    named, unnamed = _unseated_lines(unseated, limits["card_overflow_capacity"])
    project_tokens = sum(card["tokens"] for card in seated) + (
        pushed_cost([UNSEATED_INSTRUCTION, *(_unseated_text(line) for line in named)])
        if unseated
        else 0
    )
    temporary_tokens = pushed_cost([row["content"] for row in contexts])
    total = memory_tokens + project_tokens + temporary_tokens
    ceiling = limits["total_capacity"]
    over = total > ceiling

    if record_events:
        events.record(
            cur,
            "bootstrap_served",
            actor,
            detail={
                "tokens": total,
                "memory": memory_tokens,
                "topics": topic_tokens,
                "project": project_tokens,
                "cards": project_tokens,
                "unseated": len(unseated),
                "temporary": temporary_tokens,
                "project_name": project_name,
            },
        )
        if over:
            # An invariant nobody can observe is not an invariant (project-state 14).
            events.record(
                cur,
                "bootstrap_over_capacity",
                actor,
                detail={
                    "tokens": total,
                    "capacity": ceiling,
                    "memory": memory_tokens,
                    "project": project_tokens,
                    "cards": project_tokens,
                    "temporary": temporary_tokens,
                },
            )
        if schema_pending:
            # Count sessions opened against a newer schema to track migration lag.
            events.record(
                cur,
                "bootstrap_schema_behind",
                actor,
                detail={"pending": schema_pending},
            )
    return {
        "always": [{"memory_id": r["memory_id"], "content": r["content"]} for r in always],
        "project_rules": [
            {"memory_id": r["memory_id"], "content": r["content"]} for r in project_rules
        ],
        "topics": index,
        "topic_instruction": topics.INSTRUCTION if index else None,
        "project": project_name,
        "routed": routed,
        # A folder the user marked as belonging to no project is routed, and stays quiet.
        "project_instruction": (
            UNMATCHED_INSTRUCTION if project_id is None and not routed else None
        ),
        "states": state_rows,
        "task_instruction": TASK_DETAIL_INSTRUCTION if state_rows else None,
        "unseated": named,
        "unseated_more": unnamed,
        "unseated_instruction": UNSEATED_INSTRUCTION if unseated else None,
        "temporary": [
            {
                **({"context_id": r["context_id"]} if include_ids else {}),
                "content": r["content"],
                "expires_at": r["expires_at"],
            }
            for r in contexts
        ],
        "pending": pending,
        "memory_tokens": memory_tokens,
        "topic_tokens": topic_tokens,
        "card_tokens": project_tokens,
        "project_tokens": project_tokens,
        "temporary_tokens": temporary_tokens,
        "tokens": total,
        "capacity": ceiling,
        "over_budget": over,
        "schema_pending": schema_pending,
    }
