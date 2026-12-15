"""Manage tasks, current state, leases, and close proposals."""

from __future__ import annotations

import datetime as dt
from typing import Any, Literal, get_args
from uuid import UUID

import psycopg

from mashu import capacity, config, events, projects, redact, settings
from mashu.errors import (
    ClosedTaskError,
    DuplicateTaskError,
    MalformedRequestError,
    MashuError,
    OverLimit,
    OverLimitError,
    StaleStateError,
)
from mashu.tokens import ROW_OVERHEAD, estimate_tokens, pushed_cost

#: The three ways a task can end (6).
Outcome = Literal["completed", "abandoned", "superseded"]
OUTCOMES: tuple[str, ...] = get_args(Outcome)
#: What proposing each outcome claims.
OUTCOME_MEANINGS = {
    "completed": "the goal is reached",
    "abandoned": "the work was given up",
    "superseded": "another task took it over",
}

#: Advisory lock class, in the namespace capacity.py opened.
LOCK_PROJECT_STATE = 3

#: The ceilings 5.3 puts on one current state. goal and status ride on every bootstrap
#: card of the project, so they are held to a line each. The CHECK constraints keep the
#: wider ceilings of 0004, because states written under them are carried forward.
TEXT_LIMITS = {"goal": 80, "approach": 500, "status_text": 120}

#: Where the words that do not fit on the card belong.
CARD_FIELD_ADVICE = {
    "goal": "goal names the outcome that ends the task; put requirements and method in approach",
    "status_text": (
        "status says where the task stands in a sentence or two; what was done is in git "
        "log, commits and paths go in artifacts, and remaining work in next_actions"
    ),
}

#: How a card over its own ceiling gets back under it.
CARD_ADVICE = (
    "shorten the task name, goal, or status, or drop detail indicators by clearing "
    "approach or list fields that are no longer needed"
)
LIST_FIELDS = ("open_questions", "blockers", "next_actions")
LIST_MAX_ITEMS = 5
LIST_MAX_CHARS = 300

#: The stage a task's work is in, which the person or agent writing the state names. It says
#: nothing about the lifecycle, a close proposal, or blockers, and no write infers it.
Phase = Literal["planned", "working", "verifying", "waiting_user", "waiting_external", "blocked"]
PHASES: tuple[str, ...] = get_args(Phase)

#: What each field is called wherever a state is delivered.
EDITABLE_FIELDS = ("goal", "approach", "status_text", "phase", *LIST_FIELDS)

STATE_LABELS = {
    "goal": "goal",
    "approach": "approach",
    "status_text": "status",
    "phase": "phase",
    "open_questions": "open questions",
    "blockers": "blockers",
    "next_actions": "next actions",
}

CARD_COUNT_LABELS = {
    "open_questions": ("open question", "open questions"),
    "blockers": ("blocker", "blockers"),
    "next_actions": ("next action", "next actions"),
}

_STATE_KEYS = (
    "goal",
    "approach",
    "status_text",
    "phase",
    "open_questions",
    "blockers",
    "next_actions",
    "updated_at",
    "updated_by",
    "rulings_count",
)

#: How a state is titled wherever it is shown.
_HEADINGS = {
    "active": "State as of {date}",
    "dormant": "Last known state as of {date}",
    "closed": "Final state as of {date}",
}

#: Rulings in force on the task, which its card names; every read that costs a card carries it.
_RULINGS_COUNT_WITHDRAWAL_ONLY = """
(SELECT count(*) FROM ruling r
 WHERE r.task_id = t.task_id
   AND NOT EXISTS (SELECT 1 FROM ruling_withdrawal w WHERE w.ruling_id = r.ruling_id))::int
"""

_RULINGS_COUNT = """
(SELECT count(*) FROM ruling r
 WHERE r.task_id = t.task_id
   AND NOT EXISTS (SELECT 1 FROM ruling_withdrawal w WHERE w.ruling_id = r.ruling_id)
   AND NOT EXISTS (SELECT 1 FROM ruling_settlement s WHERE s.ruling_id = r.ruling_id)
   AND NOT EXISTS (SELECT 1 FROM ruling_supersession p WHERE p.supersedes_id = r.ruling_id))::int
"""

_ACTIVITY = """
CASE WHEN t.status = 'closed'    THEN 'closed'
     WHEN now() <= t.active_until THEN 'active'
     ELSE 'dormant' END
"""

#: Join close proposals into task reads and task listings.
_PROPOSAL_COLUMNS = """
       cp.outcome AS proposed_outcome, cp.reason AS proposed_reason,
       cp.state_at AS proposed_against, cp.proposed_at, cp.proposed_by
"""
_PROPOSAL_JOIN = "LEFT JOIN task_close_proposal cp ON cp.task_id = t.task_id"
_NO_PROPOSAL_COLUMNS = """
       NULL AS proposed_outcome, NULL AS proposed_reason,
       NULL AS proposed_against, NULL AS proposed_at, NULL AS proposed_by
"""


# Joining with USING keeps one task_id. Reading the joined row lets a store waiting for
# migration 0030 supply the same card without naming a column it does not have.
_TASK_WITH_STATE = "(task JOIN task_state USING (task_id)) AS t"


def _task_row(
    include_proposals: bool,
    include_rulings: bool = True,
    include_ruling_outcomes: bool = True,
) -> str:
    proposal_columns = _PROPOSAL_COLUMNS if include_proposals else _NO_PROPOSAL_COLUMNS
    proposal_join = _PROPOSAL_JOIN if include_proposals else ""
    if not include_rulings:
        rulings_count = "0"
    elif include_ruling_outcomes:
        rulings_count = _RULINGS_COUNT
    else:
        rulings_count = _RULINGS_COUNT_WITHDRAWAL_ONLY
    return f"""
SELECT t.*, p.name AS project_name, {_ACTIVITY} AS activity,
       clock_timestamp() - t.updated_at AS state_age,
       {rulings_count} AS rulings_count,
{proposal_columns}
FROM {_TASK_WITH_STATE}
JOIN project p ON p.project_id = t.project_id
{proposal_join}
"""


_TASK_ROW = _task_row(True)


def _floor() -> float:
    """The lowest score worth fetching, on match.py's terms."""
    return min(config.SHOW_THRESHOLD, config.match_threshold())


def _lock(cur: psycopg.Cursor) -> None:
    cur.execute(
        "SELECT pg_advisory_xact_lock(%s, %s)",
        (capacity.LOCK_NAMESPACE, LOCK_PROJECT_STATE),
    )


def _gate(fields: dict[str, str | None]) -> redact.Verdict:
    """The entrance check every project-state write passes (project-state 10)."""
    return redact.gate(fields)


def _gate_report(verdict: redact.Verdict) -> dict[str, Any]:
    report: dict[str, Any] = {"unchecked": verdict.unchecked}
    if verdict.malformed:
        report["malformed"] = verdict.malformed
    return report


def limit_problems(
    state: dict[str, Any], previous_state: dict[str, Any] | None = None
) -> list[str | OverLimit]:
    """Every field of this state over its own ceiling, and a phase outside PHASES.

    A text carried forward unchanged was admitted under the ceiling of its day, so only a
    text this write sets is held to the current one.
    """
    carried = previous_state or {}
    problems: list[str | OverLimit] = []
    for field, limit in TEXT_LIMITS.items():
        value = state.get(field)
        if value and len(value) > limit and value != carried.get(field):
            problems.append(
                OverLimit(field, limit, len(value), advice=CARD_FIELD_ADVICE.get(field))
            )
    phase = state.get("phase")
    if phase is not None and phase not in PHASES:
        problems.append(f'phase must be one of {", ".join(PHASES)}, or "" to clear it')
    for field in LIST_FIELDS:
        items = state.get(field) or []
        if len(items) > LIST_MAX_ITEMS:
            problems.append(OverLimit(field, LIST_MAX_ITEMS, len(items), unit="items"))
        for index, item in enumerate(items):
            if item and len(item) > LIST_MAX_CHARS:
                problems.append(OverLimit(f"{field}[{index}]", LIST_MAX_CHARS, len(item)))
    return problems


def _check_limits(
    state: dict[str, Any],
    *,
    limits: dict[str, int],
    name: str | None = None,
    previous_name: str | None = None,
    previous_state: dict[str, Any] | None = None,
) -> None:
    """Refuse oversized fields in words, before the CHECK constraint does."""
    problems = limit_problems(state, previous_state)
    if problems:
        raise MalformedRequestError(problems)
    if name is None:
        return
    previous_detail = (
        state_cost(previous_name, previous_state)
        if previous_name is not None and previous_state is not None
        else None
    )
    detail_tokens = state_cost(name, state)
    detail_limit = limits["task_detail_capacity"]
    if detail_tokens > detail_limit and not (
        previous_detail is not None and detail_tokens < previous_detail
    ):
        raise OverLimitError("task detail", detail_limit, detail_tokens, unit="estimated tokens")
    previous_card = (
        card_cost(previous_name, previous_state)
        if previous_name is not None and previous_state is not None
        else None
    )
    card_tokens = card_cost(name, state)
    card_limit = limits["task_card_capacity"]
    if card_tokens > card_limit and not (previous_card is not None and card_tokens < previous_card):
        raise OverLimitError(
            "task bootstrap card",
            card_limit,
            card_tokens,
            unit="estimated tokens",
            advice=CARD_ADVICE,
            breakdown=card_breakdown(name, state),
        )


def _clean(value: str | None) -> str | None:
    """Empty is absent. A field cleared by a replacement holds nothing."""
    if value is None:
        return None
    value = value.strip()
    return value or None


def _clean_list(items: list[str] | None) -> list[str]:
    return [item.strip() for item in (items or []) if item and item.strip()]


def replaced_state(current: dict[str, Any], **given: Any) -> dict[str, Any]:
    """The state a replacement leaves: each field given replaces, each omitted one stays."""
    return _state_of(
        **{
            field: current.get(field) if given.get(field) is None else given[field]
            for field in (*EDITABLE_FIELDS, "rulings_count")
        }
    )


def _state_of(**fields: Any) -> dict[str, Any]:
    return {
        "goal": _clean(fields.get("goal")),
        "approach": _clean(fields.get("approach")),
        "status_text": _clean(fields.get("status_text")),
        "phase": _clean(fields.get("phase")),
        "open_questions": _clean_list(fields.get("open_questions")),
        "blockers": _clean_list(fields.get("blockers")),
        "next_actions": _clean_list(fields.get("next_actions")),
        # Not a column of task_state; the card names it, so the budget check needs it.
        "rulings_count": fields.get("rulings_count") or 0,
    }


def state_text(name: str, state: dict[str, Any]) -> str:
    """The full current state returned only when a task is explicitly fetched."""
    parts = [name]
    for field in ("goal", "approach", "status_text", "phase"):
        if state.get(field):
            parts.append(f"{STATE_LABELS[field]}: {state[field]}")
    for field in LIST_FIELDS:
        items = state.get(field) or []
        if items:
            parts.append(f"{STATE_LABELS[field]}:")
            parts.extend(f"- {item}" for item in items)
    return "\n".join(parts)


def state_cost(name: str, state: dict[str, Any]) -> int:
    """Storage/read cost of a task's complete current state."""
    return pushed_cost([state_text(name, state)])


def _card_lines(name: str, state: dict[str, Any]) -> list[tuple[str, str]]:
    """The card's lines in the order shown, each under the component it comes from."""
    parts = [("name", name)]
    for field in ("goal", "status_text", "phase"):
        if state.get(field):
            parts.append((field, f"{STATE_LABELS[field]}: {state[field]}"))
    available: list[str] = []
    if state.get("approach"):
        available.append("approach")
    for field in LIST_FIELDS:
        count = len(state.get(field) or [])
        if count:
            singular, plural = CARD_COUNT_LABELS[field]
            available.append(f"{count} {singular if count == 1 else plural}")
    # Every task read counts the rulings in force; a state built for a write carries the
    # count that write leaves.
    ruled = state.get("rulings_count") or 0
    if ruled:
        available.append(f"{ruled} user ruling{'' if ruled == 1 else 's'}")
    if available:
        parts.append(("details", f"details: {', '.join(available)}"))
    return parts


def card_text(name: str, state: dict[str, Any]) -> str:
    """The compact pointer pushed at bootstrap so full detail can be fetched."""
    return "\n".join(line for _, line in _card_lines(name, state))


def card_cost(name: str, state: dict[str, Any]) -> int:
    """Push cost of one task's bootstrap index card."""
    return pushed_cost([card_text(name, state)])


def card_breakdown(name: str, state: dict[str, Any]) -> dict[str, int]:
    """Attribute the card cost to its components; the parts sum to `card_cost`.

    The estimate rounds up over the whole text, so each line is charged what adding it
    (with its separator) adds to the running estimate rather than its own estimate.
    """
    components = ("name", "goal", "status_text", *(("phase",) if state.get("phase") else ()))
    breakdown = {**dict.fromkeys(components, 0), "details": 0, "overhead": ROW_OVERHEAD}
    lines: list[str] = []
    before = 0
    for component, line in _card_lines(name, state):
        lines.append(line)
        now = estimate_tokens("\n".join(lines))
        breakdown[component] += now - before
        before = now
    return breakdown


def budget_report(name: str, state: dict[str, Any], limits: dict[str, int]) -> dict[str, int]:
    """Where a state stands against the card and full-detail ceilings."""
    card_tokens = card_cost(name, state)
    card_limit = limits["task_card_capacity"]
    return {
        "card_tokens": card_tokens,
        "card_limit": card_limit,
        "card_remaining": card_limit - card_tokens,
        "detail_tokens": state_cost(name, state),
        "detail_limit": limits["task_detail_capacity"],
    }


def heading(activity: str, updated_at: dt.datetime) -> str:
    """The line a state is shown under, activity and date together."""
    return _HEADINGS[activity].format(date=updated_at.date().isoformat())


#: Proposal columns removed from the task dictionary in `_split`.
_PROPOSAL_KEYS = (
    "proposed_outcome",
    "proposed_reason",
    "proposed_against",
    "proposed_at",
    "proposed_by",
)


def _proposal(row: dict[str, Any]) -> dict[str, Any] | None:
    """The standing proposal that this task has ended, if an agent left one."""
    if not row.get("proposed_outcome"):
        return None
    return {
        "outcome": row["proposed_outcome"],
        "reason": row["proposed_reason"],
        "state_at": row["proposed_against"],
        "proposed_at": row["proposed_at"],
        "proposed_by": row["proposed_by"],
        "on_date": row["proposed_at"].date(),
        "stale": row["updated_at"] > row["proposed_against"],
    }


def _split(row: dict[str, Any]) -> dict[str, Any]:
    """One joined row as task, state, and the things derived from both."""
    extra = set(_STATE_KEYS) | set(_PROPOSAL_KEYS) | {"activity", "state_age", "score"}
    row.setdefault("phase", None)
    state = {key: row[key] for key in _STATE_KEYS}
    result = {
        "task": {key: value for key, value in row.items() if key not in extra},
        "state": state,
        "activity": row["activity"],
        "as_of": row["updated_at"].date(),
        "age_days": row["state_age"].days,
        "heading": heading(row["activity"], row["updated_at"]),
        "proposal": _proposal(row),
    }
    if "score" in row:
        result["score"] = row["score"]
    return result


def task_get(cur: psycopg.Cursor, task_id: UUID) -> dict[str, Any]:
    """One task, its current state, and how current that state actually is."""
    cur.execute(f"{_TASK_ROW} WHERE t.task_id = %s", (task_id,))
    row = cur.fetchone()
    if row is None:
        raise MashuError(f"no task {task_id}")
    result = _split(row)
    return {
        **result,
        **budget_report(result["task"]["name"], result["state"], settings.limits(cur)),
    }


def task_list(
    cur: psycopg.Cursor,
    *,
    project: UUID | str | None = None,
    activity: str = "active",
    include_proposals: bool = True,
    include_rulings: bool = True,
    include_ruling_outcomes: bool = True,
) -> list[dict[str, Any]]:
    """Tasks in one activity, newest activity first.

    The include flags let a store with pending migrations be read without the tables it lacks.
    """
    if activity not in ("active", "dormant", "open", "closed", "all"):
        raise MashuError(f"unknown activity '{activity}'")
    project_id = projects.require_project(cur, project)["project_id"] if project else None
    where = {
        "active": "t.status = 'open' AND now() <= t.active_until",
        "dormant": "t.status = 'open' AND now() > t.active_until",
        "open": "t.status = 'open'",
        "closed": "t.status = 'closed'",
        "all": "TRUE",
    }[activity]
    task_row = _task_row(include_proposals, include_rulings, include_ruling_outcomes)
    cur.execute(
        f"""
        {task_row}
        WHERE {where} AND (%(project)s::uuid IS NULL OR t.project_id = %(project)s::uuid)
        ORDER BY t.last_activity_at DESC, t.task_id
        """,
        {"project": project_id},
    )
    return [_split(row) for row in cur.fetchall()]


# creation, and the match that stops a task being created twice (5.2)

_CANDIDATES = f"""
SELECT * FROM (
    SELECT t.*, p.name AS project_name, {_ACTIVITY} AS activity,
           clock_timestamp() - t.updated_at AS state_age,
           {_RULINGS_COUNT} AS rulings_count,
           greatest(
               similarity(t.name, %(name)s),
               CASE WHEN %(goal)s = '' OR coalesce(t.goal, '') = '' THEN 0
                    ELSE similarity(t.goal, %(goal)s) END
           ) AS score
    FROM {_TASK_WITH_STATE}
    JOIN project p ON p.project_id = t.project_id
    WHERE t.project_id = %(project)s AND t.status = 'open'
) c
WHERE c.score >= %(floor)s
ORDER BY c.score DESC, c.last_activity_at DESC
LIMIT %(limit)s
"""


def similar_open_tasks(
    cur: psycopg.Cursor, *, project_id: UUID, name: str, goal: str | None = None, limit: int = 5
) -> list[dict[str, Any]]:
    """Open tasks in this project whose name or goal reads like this one."""
    cur.execute(
        _CANDIDATES,
        {
            "project": project_id,
            "name": name,
            "goal": goal or "",
            "floor": _floor(),
            "limit": limit,
        },
    )
    return [_split(row) for row in cur.fetchall()]


def task_create(
    cur: psycopg.Cursor,
    *,
    project: UUID | str,
    name: str,
    actor: str,
    goal: str | None = None,
    approach: str | None = None,
    status_text: str | None = None,
    phase: str | None = None,
    open_questions: list[str] | None = None,
    blockers: list[str] | None = None,
    next_actions: list[str] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Open a task, unless one that reads like it is already open here."""
    home = projects.require_project_held(cur, project)
    name = (name or "").strip()
    if not name:
        raise MashuError("a task needs a name: it is what the duplicate match reads")
    state = _state_of(
        goal=goal,
        approach=approach,
        status_text=status_text,
        phase=phase,
        open_questions=open_questions,
        blockers=blockers,
        next_actions=next_actions,
    )
    _check_limits(state, limits=settings.limits(cur), name=name)
    verdict = _gate({"name": name, **_texts(state)})

    # Held from before the match until the insert commits.
    _lock(cur)

    candidates = similar_open_tasks(
        cur, project_id=home["project_id"], name=name, goal=state["goal"]
    )
    threshold = config.match_threshold()
    hits = [c for c in candidates if c["score"] >= threshold]
    if hits and not force:
        named = ", ".join(f"{c['task']['name']} ({str(c['task']['task_id'])[:8]})" for c in hits)
        raise DuplicateTaskError(
            f"{len(hits)} open task(s) in '{home['name']}' already read like this: {named}. "
            "Continue one of them, or create this anyway with force.",
            hits,
        )

    lease = config.task_lease_days()
    cur.execute(
        """
        INSERT INTO task (project_id, name, created_by, last_activity_at, active_until)
        VALUES (%s, %s, %s, now(), now() + make_interval(days => %s::int))
        RETURNING task_id
        """,
        (home["project_id"], name, actor, lease),
    )
    task_id = cur.fetchone()["task_id"]
    cur.execute(
        """
        INSERT INTO task_state (task_id, goal, approach, status_text, phase,
                                open_questions, blockers, next_actions, updated_by)
        VALUES (%(task)s, %(goal)s, %(approach)s, %(status_text)s, %(phase)s,
                %(open_questions)s, %(blockers)s, %(next_actions)s, %(actor)s)
        """,
        {"task": task_id, "actor": actor, **state},
    )
    events.record(
        cur,
        "task_created",
        actor,
        detail={
            "task_id": str(task_id),
            "project": home["name"],
            "name": name,
            "tokens": card_cost(name, state),
            "detail_tokens": state_cost(name, state),
            "forced_over": [str(c["task"]["task_id"]) for c in hits] or None,
        },
    )
    return {
        **task_get(cur, task_id),
        "candidates": candidates,
        "card_share": card_share(cur, home),
        **_gate_report(verdict),
    }


def _texts(state: dict[str, Any]) -> dict[str, str | None]:
    """Every free-text field of a state, labelled for the entrance check."""
    out = {field: state.get(field) for field in TEXT_LIMITS}
    for field in LIST_FIELDS:
        out.update(redact.items(field, state.get(field)))
    return out


# search (5.2, 13.1)

#: Whether every whitespace-separated term of the query appears in the text. Trigrams score a
#: short Japanese query against a longer Japanese text near zero, so containment backs them up.
_HAS_TERMS = (
    "(SELECT coalesce(bool_and(strpos(lower({text}), lower(term)) > 0), false) "
    "FROM unnest(%(terms)s::text[]) AS term)"
)

_SEARCH = f"""
SELECT * FROM (
    SELECT t.*, p.name AS project_name, {_ACTIVITY} AS activity,
           clock_timestamp() - t.updated_at AS state_age,
           {_RULINGS_COUNT} AS rulings_count,
           greatest(
               similarity(t.name, %(query)s),
               similarity(coalesce(t.goal, ''), %(query)s),
               similarity(coalesce(t.status_text, ''), %(query)s),
               CASE WHEN {
    _HAS_TERMS.format(
        text="t.name || ' ' || coalesce(t.goal, '') || ' ' || coalesce(t.status_text, '')"
    )
}
                    THEN 1 ELSE 0 END
           ) AS score
    FROM {_TASK_WITH_STATE}
    JOIN project p ON p.project_id = t.project_id
    WHERE (%(project)s::uuid IS NULL OR t.project_id = %(project)s::uuid)
      AND (%(closed)s OR t.status = 'open')
) c
WHERE c.score >= %(floor)s
ORDER BY c.score DESC, c.last_activity_at DESC
LIMIT %(limit)s
"""


def task_search(
    cur: psycopg.Cursor,
    query: str,
    *,
    project: UUID | str | None = None,
    include_closed: bool = False,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Tasks whose name, goal or status reads like this."""
    project_id = projects.require_project(cur, project)["project_id"] if project else None
    cur.execute(
        _SEARCH,
        {
            "query": query,
            "terms": search_terms(query),
            "project": project_id,
            "closed": include_closed,
            "floor": _floor(),
            "limit": limit,
        },
    )
    return [_split(row) for row in cur.fetchall()]


def search_terms(query: str) -> list[str]:
    """The query's whitespace-separated terms, all of which a containment match needs."""
    return (query or "").split()


_RULING_SEARCH = f"""
SELECT r.ruling_id, r.ruling, r.user_instruction AS user_said, r.created_at, t.task_id,
       t.name AS task_name, t.status AS task_status, p.name AS project_name,
       (w.ruling_id IS NOT NULL) AS withdrawn,
       CASE
           WHEN w.ruling_id IS NOT NULL THEN 'withdrawn'
           WHEN st.ruling_id IS NOT NULL THEN 'settled'
           WHEN sp.supersedes_id IS NOT NULL THEN 'superseded'
           ELSE 'in_force'
       END AS status,
       st.settled_in,
       sp.ruling_id AS superseded_by
FROM ruling r
JOIN task t ON t.task_id = r.task_id
JOIN project p ON p.project_id = t.project_id
LEFT JOIN ruling_withdrawal w ON w.ruling_id = r.ruling_id
LEFT JOIN ruling_settlement st ON st.ruling_id = r.ruling_id
LEFT JOIN ruling_supersession sp ON sp.supersedes_id = r.ruling_id
WHERE (%(project)s::uuid IS NULL OR t.project_id = %(project)s::uuid)
  AND (%(closed)s OR t.status = 'open')
  AND cardinality(%(terms)s::text[]) > 0
  AND {_HAS_TERMS.format(text="r.ruling || ' ' || r.user_instruction")}
ORDER BY (w.ruling_id IS NOT NULL OR st.ruling_id IS NOT NULL OR sp.supersedes_id IS NOT NULL),
         r.created_at DESC, r.ruling_id DESC
LIMIT %(limit)s
"""


def ruling_search(
    cur: psycopg.Cursor,
    query: str,
    *,
    project: UUID | str | None = None,
    include_closed: bool = False,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Rulings of any task whose text or the user's words hold every term, those in force
    first."""
    project_id = projects.require_project(cur, project)["project_id"] if project else None
    cur.execute(
        _RULING_SEARCH,
        {
            "terms": search_terms(query),
            "project": project_id,
            "closed": include_closed,
            "limit": limit,
        },
    )
    return cur.fetchall()


# the budget (5.3, 8)

_ACTIVE_STATES = f"""
SELECT ts.*, t.name, t.last_activity_at, p.project_id, {_RULINGS_COUNT} AS rulings_count
FROM task t
JOIN project p ON p.project_id = t.project_id
JOIN task_state ts ON ts.task_id = t.task_id
WHERE t.status = 'open' AND now() <= t.active_until
"""


def active_state_costs(cur: psycopg.Cursor) -> list[dict[str, Any]]:
    """What every active task's bootstrap card costs, heaviest first."""
    cur.execute(_ACTIVE_STATES)
    rows = [
        {
            "task_id": row["task_id"],
            "name": row["name"],
            "project_id": row["project_id"],
            "last_activity_at": row["last_activity_at"],
            "tokens": card_cost(row["name"], row),
        }
        for row in cur.fetchall()
    ]
    return sorted(rows, key=lambda row: row["tokens"], reverse=True)


def pushed_totals(cur: psycopg.Cursor) -> dict[str, Any]:
    """What active state costs per project, and at its worst."""
    rows = active_state_costs(cur)
    by_project: dict[UUID, int] = {}
    for row in rows:
        by_project[row["project_id"]] = by_project.get(row["project_id"], 0) + row["tokens"]
    return {
        "projects": by_project,
        "worst": max(by_project.values(), default=0),
        "count": len(rows),
    }


def seat_cards(rows: list[dict[str, Any]], capacity: int) -> tuple[list, list]:
    """Split cards, newest activity first, into those delivered and those only named.

    See project-state 8.

    The first card that does not fit ends the delivered run, so a smaller older card never
    takes a seat ahead of a newer one.
    """
    ordered = sorted(rows, key=lambda row: row["last_activity_at"], reverse=True)
    spent = 0
    for at, row in enumerate(ordered):
        if spent + row["tokens"] > capacity:
            return ordered[:at], ordered[at:]
        spent += row["tokens"]
    return ordered, []


def card_share(cur: psycopg.Cursor, project: dict[str, Any]) -> dict[str, Any]:
    """Which active tasks beside this project's lose their card, after a write (project-state 8).

    A write is never refused for the project's share; the oldest cards fall out of delivery
    instead, and the writer is told which, so a needless task shows what it hid.
    """
    rows = [row for row in active_state_costs(cur) if row["project_id"] == project["project_id"]]
    capacity = settings.limit(cur, "project_capacity")
    _, unseated = seat_cards(rows, capacity)
    return {
        "boundary": "this project",
        "capacity": capacity,
        "tokens": sum(row["tokens"] for row in rows),
        "unseated": [{"task_id": row["task_id"], "name": row["name"]} for row in unseated],
    }


# the current state, and the lease (5.3, 7)


def _require_open(cur: psycopg.Cursor, task_id: UUID) -> dict[str, Any]:
    """The task row, locked, or an error saying a person has ended it."""
    cur.execute("SELECT * FROM task WHERE task_id = %s FOR UPDATE", (task_id,))
    row = cur.fetchone()
    if row is None:
        raise MashuError(f"no task {task_id}")
    if row["status"] == "closed":
        raise ClosedTaskError(
            f"task '{row['name']}' was closed as {row['outcome']}; "
            "reopening it is the user's call (`mashu task reopen <id>`)"
        )
    return row


def _renew(cur: psycopg.Cursor, task_id: UUID) -> None:
    """Extend the lease from this moment. Every sign of activity comes through here."""
    cur.execute(
        """
        UPDATE task
        SET last_activity_at = clock_timestamp(),
            active_until = clock_timestamp() + make_interval(days => %s::int)
        WHERE task_id = %s
        """,
        (config.task_lease_days(), task_id),
    )


def _changed_texts(
    state: dict[str, Any],
    previous: dict[str, Any],
    *,
    name: str | None = None,
    previous_name: str | None = None,
) -> dict[str, str | None]:
    """The texts of `state` that differ from `previous`, labelled for the entrance check.

    A text carried forward was checked when it was written, so a write that does not change it
    is not refused over it.
    """
    before = _texts(previous)
    changed = {label: text for label, text in _texts(state).items() if before.get(label) != text}
    if name is not None and name != previous_name:
        changed["name"] = name
    return changed


def task_update(
    cur: psycopg.Cursor,
    task_id: UUID,
    *,
    actor: str,
    expect_updated_at: dt.datetime,
    goal: str | None = None,
    approach: str | None = None,
    status_text: str | None = None,
    phase: str | None = None,
    open_questions: list[str] | None = None,
    blockers: list[str] | None = None,
    next_actions: list[str] | None = None,
    name: str | None = None,
    project: UUID | str | None = None,
    session: UUID | None = None,
    history: dict[str, Any] | None = None,
    rulings_count: int | None = None,
) -> dict[str, Any]:
    """Replace the fields given, keeping each omitted one; "" or [] clears a field.

    Optionally edits the task's label and project too. `session` names the MCP server
    process writing, and `history` is what task_checkpoint wrote with this state; both are
    kept on the state-replaced event, since a write freezes no checkpoint row.
    `rulings_count` is how many rulings stand once that history is written, which the card
    budget is checked against; left out, it is the count the task holds now.
    """
    if expect_updated_at.utcoffset() is None:
        # An offset-less time never equals the stored one, so it would read as a lost race.
        raise MashuError(
            "expect_updated_at needs its UTC offset; pass updated_at as task_get returned it"
        )
    _lock(cur)
    task = _require_open(cur, task_id)
    current = task_get(cur, task_id)
    new_name = task["name"] if name is None else name.strip()
    if not new_name:
        raise MashuError("a task needs a name: it is what the duplicate match reads")
    home = projects.require_project_held(cur, task["project_id"] if project is None else project)
    state = replaced_state(
        current["state"],
        goal=goal,
        approach=approach,
        status_text=status_text,
        phase=phase,
        open_questions=open_questions,
        blockers=blockers,
        next_actions=next_actions,
        rulings_count=rulings_count,
    )
    _check_limits(
        state,
        limits=settings.limits(cur),
        name=new_name,
        previous_name=task["name"],
        previous_state=current["state"],
    )
    verdict = _gate(
        _changed_texts(state, current["state"], name=new_name, previous_name=task["name"])
    )

    if current["state"]["updated_at"] != expect_updated_at:
        raise StaleStateError(
            "this state was replaced by "
            f"{current['state']['updated_by']} at {current['state']['updated_at']:%Y-%m-%d %H:%M}; "
            "the card of the version that won is attached, but it carries no list contents, "
            "so call task_get for the full state, merge your change into it, and resend with "
            "its updated_at",
            current,
        )

    identity_changed = new_name != task["name"] or home["project_id"] != task["project_id"]
    if identity_changed:
        candidates = similar_open_tasks(
            cur,
            project_id=home["project_id"],
            name=new_name,
            goal=state["goal"],
        )
        hits = [
            row
            for row in candidates
            if row["task"]["task_id"] != task_id and row["score"] >= config.match_threshold()
        ]
        if hits:
            named = ", ".join(
                f"{row['task']['name']} ({str(row['task']['task_id'])[:8]})" for row in hits
            )
            raise DuplicateTaskError(
                f"{len(hits)} open task(s) in '{home['name']}' already read like this: "
                f"{named}. Keep this task's name/project distinct.",
                hits,
            )

    cur.execute(
        "UPDATE task SET name = %s, project_id = %s WHERE task_id = %s",
        (new_name, home["project_id"], task_id),
    )

    cur.execute(
        """
        UPDATE task_state
        SET goal = %(goal)s, approach = %(approach)s, status_text = %(status_text)s,
            phase = %(phase)s, open_questions = %(open_questions)s, blockers = %(blockers)s,
            next_actions = %(next_actions)s, updated_at = clock_timestamp(),
            updated_by = %(actor)s
        WHERE task_id = %(task)s
        """,
        {"task": task_id, "actor": actor, **state},
    )
    _renew(cur, task_id)
    events.record(
        cur,
        "task_state_replaced",
        actor,
        detail={
            "task_id": str(task_id),
            "session": str(session) if session else None,
            "tokens": card_cost(new_name, state),
            "detail_tokens": state_cost(new_name, state),
            "from_name": task["name"] if new_name != task["name"] else None,
            "to_name": new_name if new_name != task["name"] else None,
            "from_project_id": (
                str(task["project_id"]) if home["project_id"] != task["project_id"] else None
            ),
            "to_project_id": (
                str(home["project_id"]) if home["project_id"] != task["project_id"] else None
            ),
            **(history or {}),
        },
    )
    return {**task_get(cur, task_id), "card_share": card_share(cur, home), **_gate_report(verdict)}


def append_next_action(
    cur: psycopg.Cursor, task_id: UUID, text: str, *, actor: str
) -> dict[str, Any]:
    """Add one next action, leaving every other field as it stands."""
    text = (text or "").strip()
    if not text:
        raise MashuError("a next action needs something in it")
    _lock(cur)
    task = _require_open(cur, task_id)
    current = task_get(cur, task_id)
    state = replaced_state(current["state"])
    if text in state["next_actions"]:
        return {**current, "appended": False, "reason": "this next action is already on the task"}
    state["next_actions"] = [*state["next_actions"], text]
    _check_limits(
        state,
        limits=settings.limits(cur),
        name=task["name"],
        previous_name=task["name"],
        previous_state=current["state"],
    )
    verdict = _gate(_changed_texts(state, current["state"]))

    cur.execute(
        "UPDATE task_state SET next_actions = %s, updated_at = clock_timestamp(), "
        "updated_by = %s WHERE task_id = %s",
        (state["next_actions"], actor, task_id),
    )
    _renew(cur, task_id)
    events.record(
        cur,
        "task_next_action_appended",
        actor,
        detail={
            "task_id": str(task_id),
            "tokens": card_cost(task["name"], state),
            "detail_tokens": state_cost(task["name"], state),
        },
    )
    return {**task_get(cur, task_id), **_gate_report(verdict), "appended": True}


def touch(cur: psycopg.Cursor, task_id: UUID, *, actor: str) -> dict[str, Any]:
    """Say the work is still current, without claiming anything about it."""
    _require_open(cur, task_id)
    was = task_get(cur, task_id)["activity"]
    _renew(cur, task_id)
    events.record(cur, "task_touched", actor, detail={"task_id": str(task_id), "was": was})
    return task_get(cur, task_id)


def pause(cur: psycopg.Cursor, task_id: UUID, *, actor: str) -> dict[str, Any]:
    """Move an open task out of startup delivery by expiring its active lease now."""
    _require_open(cur, task_id)
    cur.execute(
        "UPDATE task SET active_until = clock_timestamp() - interval '1 second' WHERE task_id = %s",
        (task_id,),
    )
    events.record(cur, "task_paused", actor, detail={"task_id": str(task_id)})
    return task_get(cur, task_id)


def lock_close_snapshot(cur: psycopg.Cursor, task_id: UUID) -> dict[str, Any]:
    """Lock an open task and return the state and proposal that still stand on it."""
    _lock(cur)
    _require_open(cur, task_id)
    return task_get(cur, task_id)


# ending, which is a person's judgement (6)

#: What a reason for ending a task may run to, proposed or given at close.
PROPOSAL_REASON_MAX = 500


def propose_close(
    cur: psycopg.Cursor, task_id: UUID, *, outcome: str, reason: str, actor: str
) -> dict[str, Any]:
    """Say that this task looks ended, without ending it."""
    problems: list[str | OverLimit] = []
    if outcome not in OUTCOMES:
        problems.append(f"outcome must be one of {', '.join(OUTCOMES)}")
    reason = (reason or "").strip()
    if not reason:
        problems.append(
            "reason needs the grounds: what makes this look finished, given up, or replaced"
        )
    elif len(reason) > PROPOSAL_REASON_MAX:
        problems.append(OverLimit("reason", PROPOSAL_REASON_MAX, len(reason)))
    if problems:
        raise MalformedRequestError(problems)
    _lock(cur)
    task = _require_open(cur, task_id)
    verdict = _gate({"reason": reason})
    current = task_get(cur, task_id)
    cur.execute(
        """
        INSERT INTO task_close_proposal
               (task_id, outcome, reason, state_at, proposed_at, proposed_by)
        VALUES (%s, %s, %s, %s, clock_timestamp(), %s)
        ON CONFLICT (task_id) DO UPDATE
        SET outcome = EXCLUDED.outcome, reason = EXCLUDED.reason,
            state_at = EXCLUDED.state_at, proposed_at = EXCLUDED.proposed_at,
            proposed_by = EXCLUDED.proposed_by
        """,
        (task_id, outcome, reason, current["state"]["updated_at"], actor),
    )
    events.record(
        cur,
        "task_close_proposed",
        actor,
        detail={"task_id": str(task_id), "name": task["name"], "outcome": outcome},
    )
    return {**task_get(cur, task_id), **_gate_report(verdict)}


def withdraw_proposal(cur: psycopg.Cursor, task_id: UUID, *, actor: str) -> dict[str, Any]:
    """Take a proposal back, leaving the task exactly as it was."""
    _require_open(cur, task_id)
    cur.execute(
        "DELETE FROM task_close_proposal WHERE task_id = %s RETURNING outcome",
        (task_id,),
    )
    row = cur.fetchone()
    if row is None:
        raise MashuError("no close proposal stands on this task")
    events.record(
        cur,
        "task_close_proposal_withdrawn",
        actor,
        detail={"task_id": str(task_id), "was": row["outcome"]},
    )
    return task_get(cur, task_id)


def close(
    cur: psycopg.Cursor, task_id: UUID, *, outcome: str, actor: str, reason: str | None = None
) -> dict[str, Any]:
    """End a task, on an outcome somebody chose."""
    if outcome not in OUTCOMES:
        raise MashuError(f"outcome must be one of {', '.join(OUTCOMES)}")
    reason = reason.strip() if reason and reason.strip() else None
    if reason and len(reason) > PROPOSAL_REASON_MAX:
        raise MalformedRequestError([OverLimit("reason", PROPOSAL_REASON_MAX, len(reason))])
    _lock(cur)
    task = _require_open(cur, task_id)
    cur.execute(
        "DELETE FROM task_close_proposal WHERE task_id = %s RETURNING outcome, reason",
        (task_id,),
    )
    proposal = cur.fetchone()
    if reason is None and proposal is not None and proposal["outcome"] == outcome:
        # Agreeing with the proposal takes its reason; another outcome disagrees with it.
        reason = proposal["reason"]
    verdict = _gate({"reason": reason})
    from mashu import task_history

    # The checkpoint's what_changed has its own ceiling, which a reason at its limit passes
    # once the prefix is added. Only that copy is cut; close_reason keeps the whole text.
    what_changed = f"closed as {outcome}" + (f": {reason}" if reason else "")
    ceiling = task_history.HISTORY_LIMITS["what_changed"]
    if len(what_changed) > ceiling:
        what_changed = what_changed[: ceiling - 1] + "…"
    task_history._freeze_current(cur, task_id, actor=actor, what_changed=what_changed)
    cur.execute(
        """
        UPDATE task
        SET status = 'closed', outcome = %s, close_reason = %s, closed_at = now()
        WHERE task_id = %s
        """,
        (outcome, reason, task_id),
    )
    events.record(
        cur,
        "task_closed",
        actor,
        detail={
            "task_id": str(task_id),
            "name": task["name"],
            "outcome": outcome,
            "proposed": proposal["outcome"] if proposal else None,
            # close_reason is cleared on reopen, so the whole reason stays here.
            "reason": reason,
        },
    )
    return {**task_get(cur, task_id), **_gate_report(verdict)}


def reopen(cur: psycopg.Cursor, task_id: UUID, *, actor: str) -> dict[str, Any]:
    """Take back a closure, leaving no record of it on the task."""
    cur.execute("SELECT * FROM task WHERE task_id = %s FOR UPDATE", (task_id,))
    task = cur.fetchone()
    if task is None:
        raise MashuError(f"no task {task_id}")
    if task["status"] != "closed":
        raise MashuError(f"task '{task['name']}' is already open")
    # An open task in a removed project could be read but never written again.
    projects.require_project_held(cur, task["project_id"])
    cur.execute(
        """
        UPDATE task
        SET status = 'open', outcome = NULL, close_reason = NULL, closed_at = NULL,
            last_activity_at = now(), active_until = now() + make_interval(days => %s::int)
        WHERE task_id = %s
        """,
        (config.task_lease_days(), task_id),
    )
    events.record(
        cur,
        "task_reopened",
        actor,
        detail={"task_id": str(task_id), "was": task["outcome"]},
    )
    return task_get(cur, task_id)
