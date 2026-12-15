"""The desktop app's way into the store: one JSON request per line on stdin.

The app starts this as its own child process and talks to it over the pipes, so there is
no port another program could reach. Each request runs in a transaction of its own,
through the same functions the terminal screens call, and is answered on one line:

    {"id": 7, "op": "review.admit", "args": {...}}
    {"id": 7, "ok": true, "result": {...}}
    {"id": 7, "ok": false, "error": "...", ...}
"""

from __future__ import annotations

import dataclasses
import http.client
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
import zlib
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, TextIO
from uuid import UUID

import psycopg

from mashu import (
    __version__,
    application,
    bootstrap,
    capacity,
    config,
    db,
    ledger,
    memories,
    memory_actions,
    memory_changes,
    migrate,
    nominations,
    projects,
    review_actions,
    routing,
    settings,
    task_actions,
    task_history,
    tasks,
    temporary,
    topics,
)
from mashu.errors import ChangedSinceReadError, MashuError
from mashu.server import _failure, _plain
from mashu.tokens import pushed_cost

ACTOR = "user"
#: Set by the desktop app on the backend it starts. An agent can run `mashu desktop-backend`
#: too; without this it cannot turn agent approval on by writing to the pipe, though one that
#: sets the variable on purpose can.
APP_ENV_VAR = "MASHU_DESKTOP_APP"

Args = dict[str, Any]


# reading the arguments


def _uuid(args: Args, name: str) -> UUID:
    try:
        return UUID(str(args[name]))
    except (KeyError, ValueError) as error:
        raise MashuError(f"{name} must be a UUID") from error


def _uuid_or_none(args: Args, name: str) -> UUID | None:
    return _uuid(args, name) if args.get(name) else None


def _uuids(args: Args, name: str) -> list[UUID] | None:
    values = args.get(name)
    if values is None:
        return None
    try:
        return [UUID(str(value)) for value in values]
    except (TypeError, ValueError) as error:
        raise MashuError(f"{name} must be a list of UUIDs") from error


def _text(args: Args, name: str) -> str:
    value = args.get(name)
    if not isinstance(value, str) or not value.strip():
        raise MashuError(f"{name} must be non-empty text")
    return value.strip()


def _optional(args: Args, name: str) -> str | None:
    """Text, with empty or missing read as none."""
    value = args.get(name)
    if value is None:
        return None
    if not isinstance(value, str):
        raise MashuError(f"{name} must be text")
    return value.strip() or None


def _lines(args: Args, name: str) -> list[str]:
    values = args.get(name) or []
    if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
        raise MashuError(f"{name} must be a list of text")
    return [value.strip() for value in values if value.strip()]


def _int(args: Args, name: str) -> int:
    value = args.get(name)
    if not isinstance(value, int) or isinstance(value, bool):
        raise MashuError(f"{name} must be a whole number")
    return value


def _days(args: Args) -> float:
    try:
        return float(args.get("days"))
    except (TypeError, ValueError) as error:
        raise MashuError(
            f"days must be a number greater than 0 and at most {config.TEMPORARY_MAX_DAYS}"
        ) from error


def _days_or_none(args: Args) -> float | None:
    value = args.get("days")
    if value is None or value == "":
        return None
    return _days(args)


def _when(value: Any, name: str) -> datetime:
    try:
        return datetime.fromisoformat(str(value))
    except ValueError as error:
        raise MashuError(f"{name} must be an ISO timestamp") from error


def _topic(args: Args) -> dict[str, Any] | None:
    """An existing topic by id, a new one described by new_topic, or none."""
    if args.get("topic_id"):
        return {"topic_id": _uuid(args, "topic_id"), "name": None}
    described = args.get("new_topic")
    if isinstance(described, dict):
        return {
            "topic_id": None,
            "name": _text(described, "name"),
            "trigger": _text(described, "trigger"),
            "project_name": _optional(described, "project"),
        }
    return None


# home and tray


def status(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    """The counts the tray shows and the notifications compare between polls.

    It is asked on every poll and every page load, so it reads only these counts rather than
    the whole snapshot the Settings status page shows.
    """
    cur.execute(
        f"""
        SELECT count(*) FILTER (WHERE n.deferred_at IS NULL) AS ready,
               count(*) FILTER (WHERE n.deferred_at IS NOT NULL) AS deferred,
               (SELECT count(*) FROM memory_change WHERE status = 'pending') AS changes
        FROM nomination n WHERE {nominations.QUEUED}
        """
    )
    counts = cur.fetchone()
    proposals = [
        {
            "task_id": row["task"]["task_id"],
            "name": row["task"]["name"],
            "project": row["task"]["project_name"],
            "outcome": row["proposal"]["outcome"],
            "proposed_at": row["proposal"]["proposed_at"],
        }
        for row in tasks.task_list(cur, activity="open")
        if row["proposal"] is not None
    ]
    return {
        "pending_ready": counts["ready"],
        "pending_deferred": counts["deferred"],
        "memory_changes": counts["changes"],
        "close_proposals": proposals,
        "schema_pending": migrate.pending(cur),
    }


def home(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return application.dashboard_counts(cur)


def choices(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    """The names and fixed choices the forms offer."""
    limits = settings.limits(cur)
    # Whole project rows, so a store without archived_at (before 0021) still answers.
    project_rows, topic_rows = db.fetch_each(
        cur,
        [
            "SELECT * FROM project ORDER BY name",
            "SELECT topic_id, name, trigger FROM topic WHERE archived_at IS NULL ORDER BY name",
        ],
    )
    return {
        "projects": [row["name"] for row in project_rows if not row.get("archived_at")],
        "topics": topic_rows,
        "outcomes": list(tasks.OUTCOMES),
        "phases": list(tasks.PHASES),
        "artifact_kinds": list(task_history.ARTIFACT_KINDS),
        "prevention_kinds": list(ledger.PREVENTION_KINDS),
        "temporary_max_days": config.TEMPORARY_MAX_DAYS,
        "ruling_chars": limits["ruling_chars"],
        "ruling_words_chars": limits["ruling_words_chars"],
        "content_limit": limits["content_limit"],
    }


# review


def review_list(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    include_deferred = bool(args.get("include_deferred"))
    rows = nominations.pending_nominations(cur, include_deferred=include_deferred)
    for row in rows:
        row["blocking_conflict_ids"] = review_actions.blocking_conflict_ids(row)
    return {
        "candidates": rows,
        "hidden_deferred": 0 if include_deferred else nominations.deferred_count(cur),
        "content_limit": settings.limit(cur, "content_limit"),
    }


def review_admit(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    delivery = args.get("delivery")
    if delivery not in ("always", "project", "topic"):
        raise MashuError("delivery must be always, project, or topic")
    topic = _topic(args) if delivery == "topic" else None
    if delivery == "topic" and topic is None:
        raise MashuError("topic delivery needs topic_id or new_topic")
    outcome = review_actions.admit(
        cur,
        _uuid(args, "nomination_id"),
        expected_version=_int(args, "expected_version"),
        delivery=delivery,
        topic=topic,
        conflict_ids=_uuids(args, "conflict_ids") or [],
        actor=ACTOR,
        project_name=_optional(args, "project"),
        project_names=_lines(args, "projects") if args.get("projects") is not None else None,
        content=_optional(args, "content"),
        why=_optional(args, "why"),
    )
    if isinstance(outcome, review_actions.Changed):
        return {"changed": outcome.what, "current": outcome.current}
    return {"admitted": outcome}


def review_to_temporary(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    outcome = review_actions.admit_as_temporary(
        cur,
        _uuid(args, "nomination_id"),
        expected_version=_int(args, "expected_version"),
        days=_days(args),
        actor=ACTOR,
        project_names=_lines(args, "projects") if args.get("projects") is not None else None,
        content=_optional(args, "content"),
    )
    if isinstance(outcome, review_actions.Changed):
        return {"changed": outcome.what, "current": outcome.current}
    return outcome


def review_revise(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return nominations.revise(
        cur, _uuid(args, "nomination_id"), content=_text(args, "content"), actor=ACTOR
    )


def review_decline(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return nominations.decline(
        cur, _uuid(args, "nomination_id"), actor=ACTOR, reason=_text(args, "reason")
    )


def review_defer(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return nominations.defer(
        cur, _uuid(args, "nomination_id"), actor=ACTOR, reason=_text(args, "reason")
    )


def review_undefer(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return nominations.undefer(cur, _uuid(args, "nomination_id"), actor=ACTOR)


# Memory changes


def change_list(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    rows = memory_changes.pending(cur)
    cur.execute("SELECT project_id, name FROM project")
    project_by_id = {row["project_id"]: row["name"] for row in cur.fetchall()}
    for row in rows:
        row["blocking_conflict_ids"] = memory_actions.blocking_conflict_ids(row)
        row["successor_project_name"] = project_by_id.get(row.get("successor_project_id"))
    return {"changes": rows, "content_limit": settings.limit(cur, "content_limit")}


def change_apply(dsn: str | None, args: Args) -> dict[str, Any]:
    """Apply the version shown, or re-propose it against what is current and say so."""
    change_id = _uuid(args, "change_id")
    try:
        with db.transaction(dsn) as cur:
            return {
                "applied": memory_actions.apply_change(
                    cur,
                    change_id,
                    version=_int(args, "version"),
                    conflict_ids=_uuids(args, "conflict_ids") or [],
                    actor=ACTOR,
                )
            }
    except ChangedSinceReadError as refusal:
        try:
            with db.transaction(dsn) as cur:
                refreshed = memory_actions.refresh_change(cur, change_id, actor=ACTOR)
        except MashuError:
            raise refusal from None
        return {"changed": True, "current": refreshed}


def change_reason(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return memory_actions.edit_change_reason(
        cur,
        _uuid(args, "change_id"),
        version=_int(args, "version"),
        target_revision_id=_uuid_or_none(args, "target_revision_id"),
        reason=_text(args, "reason"),
        actor=ACTOR,
    )


def change_edit(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    delivery = _optional(args, "delivery")
    reason_arg = args.get("reason")
    if reason_arg is not None and not isinstance(reason_arg, str):
        raise MashuError("reason must be text")
    return memory_actions.edit_change(
        cur,
        _uuid(args, "change_id"),
        version=_int(args, "version"),
        target_revision_id=_uuid_or_none(args, "target_revision_id"),
        actor=ACTOR,
        reason=reason_arg,
        successor_content=_text(args, "successor_content")
        if args.get("successor_content") is not None
        else None,
        delivery=delivery,
        project_name=_optional(args, "project"),
        topic=_topic(args) if delivery == "topic" else None,
    )


def _change_decision(status: str) -> Callable[[psycopg.Cursor, Args], dict[str, Any]]:
    def decide(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
        return memory_changes.decide(
            cur, _uuid(args, "change_id"), status=status, actor=ACTOR, reason=_text(args, "reason")
        )

    return decide


# Memories and Temporary Context


def memory_list(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    view = args.get("view", "active")
    if view not in ("active", "retired", "temporary"):
        raise MashuError("view must be active, retired, or temporary")
    return {
        "rows": application.memory_view(
            cur, view, include_expired=bool(args.get("include_expired"))
        ),
        "content_limit": settings.limit(cur, "content_limit"),
    }


def memory_get(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    row = memories.memory_details(cur, _uuid(args, "memory_id"))
    if row is None:
        raise MashuError(f"no memory {args.get('memory_id')}")
    return row


def memory_remember(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return memory_actions.remember(
        cur,
        content=_text(args, "content"),
        why=_optional(args, "why"),
        delivery=_text(args, "delivery"),
        project_name=_optional(args, "project"),
        topic=_topic(args),
        acknowledged=_uuids(args, "acknowledged"),
        actor=ACTOR,
        project_names=_lines(args, "projects"),
    )


def memory_revise(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    delivery = _optional(args, "delivery")
    why = _optional(args, "why")
    if delivery is not None or why is not None:
        return memory_actions.edit_memory(
            cur,
            _uuid(args, "memory_id"),
            content=_text(args, "content"),
            acknowledged=_uuids(args, "acknowledged"),
            actor=ACTOR,
            delivery=delivery,
            project_name=_optional(args, "project"),
            project_names=_lines(args, "projects") if args.get("projects") is not None else None,
            topic=_topic(args) if delivery == "topic" else None,
            why=why,
        )
    return memories.revise(
        cur,
        _uuid(args, "memory_id"),
        content=_text(args, "content"),
        actor=ACTOR,
        acknowledged_conflicts=_uuids(args, "acknowledged"),
    )


def memory_add_reason(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return memories.add_reason(cur, _uuid(args, "memory_id"), why=_text(args, "why"), actor=ACTOR)


def memory_restore(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    delivery = _optional(args, "delivery")
    return memory_actions.restore(
        cur,
        _uuid(args, "memory_id"),
        reason=_text(args, "reason"),
        acknowledged=_uuids(args, "acknowledged"),
        actor=ACTOR,
        delivery=delivery,
        project_name=_optional(args, "project"),
        project_names=_lines(args, "projects") if args.get("projects") is not None else None,
        topic=_topic(args) if delivery == "topic" else None,
        content=_optional(args, "content"),
    )


def memory_retire(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return memory_actions.retire(
        cur, _uuid(args, "memory_id"), reason=_text(args, "reason"), actor=ACTOR
    )


def memory_delivery(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return memory_actions.set_delivery(
        cur,
        _uuid(args, "memory_id"),
        delivery=_text(args, "delivery"),
        project_name=_optional(args, "project"),
        topic=_topic(args),
        actor=ACTOR,
        project_names=_lines(args, "projects") if args.get("projects") is not None else None,
    )


def memory_to_temporary(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return memory_actions.convert_to_temporary(
        cur,
        _uuid(args, "memory_id"),
        days=_days(args),
        actor=ACTOR,
        project_names=_lines(args, "projects") if args.get("projects") is not None else None,
        content=_optional(args, "content"),
    )


def temporary_add(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return memory_actions.add_temporary(
        cur,
        content=_text(args, "content"),
        days=_days(args),
        actor=ACTOR,
        project_name=_optional(args, "project"),
        project_names=_lines(args, "projects") if args.get("projects") is not None else (),
    )


def temporary_revise(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return memory_actions.revise_temporary(
        cur,
        _uuid(args, "context_id"),
        content=_text(args, "content"),
        project_name=_optional(args, "project"),
        actor=ACTOR,
        project_names=_lines(args, "projects") if args.get("projects") is not None else None,
        days=_days_or_none(args),
    )


def temporary_end(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return temporary.end(cur, _uuid(args, "context_id"), actor=ACTOR)


def temporary_to_memory(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    delivery = _optional(args, "delivery")
    return memory_actions.convert_temporary_to_memory(
        cur,
        _uuid(args, "context_id"),
        actor=ACTOR,
        acknowledged=_uuids(args, "acknowledged"),
        delivery=delivery,
        project_name=_optional(args, "project"),
        project_names=_lines(args, "projects") if args.get("projects") is not None else None,
        topic=_topic(args) if delivery == "topic" else None,
        why=_optional(args, "why"),
        content=_optional(args, "content"),
    )


# Work: tasks and projects


def work_tasks(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    """One task view with history; open views lead with standing, then overtaken, proposals."""
    activity = args.get("activity", "active")
    if activity not in ("active", "dormant", "closed"):
        raise MashuError("activity must be active, dormant, or closed")

    def rank(row: dict[str, Any]) -> int:
        proposal = row["proposal"]
        return 2 if proposal is None else int(proposal["stale"])

    rows = sorted(task_actions.task_view(cur, activity), key=rank)
    for row in rows:
        row["card_capacity"] = row["card_limit"]
        row["detail_capacity"] = row["detail_limit"]
    return {"tasks": rows}


def work_projects(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return {
        "projects": projects.list_projects(cur, include_archived=bool(args.get("include_archived")))
    }


def task_create(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return task_actions.create_task(
        cur,
        name=_text(args, "name"),
        project=_optional(args, "project"),
        goal=_optional(args, "goal"),
        approach=_optional(args, "approach"),
        status_text=_optional(args, "status_text"),
        phase=_optional(args, "phase"),
        open_questions=_lines(args, "open_questions")
        if args.get("open_questions") is not None
        else None,
        blockers=_lines(args, "blockers") if args.get("blockers") is not None else None,
        next_actions=_lines(args, "next_actions") if args.get("next_actions") is not None else None,
        cwd=None,
        actor=ACTOR,
        force=bool(args.get("force")),
    )


def task_update(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    """Set every editable field to what the form holds; empty clears a field."""
    return tasks.task_update(
        cur,
        _uuid(args, "task_id"),
        actor=ACTOR,
        expect_updated_at=_when(args.get("expect_updated_at"), "expect_updated_at"),
        name=_text(args, "name"),
        project=_text(args, "project"),
        goal=args.get("goal") or "",
        approach=args.get("approach") or "",
        status_text=args.get("status_text") or "",
        # A form that predates phase sends no key, which keeps the stored phase.
        phase=(_optional(args, "phase") or "") if args.get("phase") is not None else None,
        open_questions=_lines(args, "open_questions"),
        blockers=_lines(args, "blockers"),
        next_actions=_lines(args, "next_actions"),
    )


def task_accept(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    """Close on exactly the proposal, and against exactly the state, that were shown."""
    shown = args.get("proposal")
    if not isinstance(shown, dict):
        raise MashuError("proposal must be the proposal as it was shown")
    expected = {
        **shown,
        "state_at": _when(shown.get("state_at"), "proposal.state_at"),
        "proposed_at": _when(shown.get("proposed_at"), "proposal.proposed_at"),
    }
    return task_actions.accept_close_proposal(
        cur,
        _uuid(args, "task_id"),
        expected_proposal=expected,
        expected_state=_when(args.get("state_at"), "state_at"),
        actor=ACTOR,
    )


def task_close(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return task_actions.close_task(
        cur,
        _uuid(args, "task_id"),
        outcome=args.get("outcome"),
        reason=_optional(args, "reason"),
        actor=ACTOR,
    )


def task_keep(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return task_actions.keep_open(cur, _uuid(args, "task_id"), actor=ACTOR)


def task_renew(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return tasks.touch(cur, _uuid(args, "task_id"), actor=ACTOR)


def task_pause(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return tasks.pause(cur, _uuid(args, "task_id"), actor=ACTOR)


def task_reopen(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return tasks.reopen(cur, _uuid(args, "task_id"), actor=ACTOR)


def task_ruling_add(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    ruling = _text(args, "ruling")
    quote = _optional(args, "user_instruction") or ruling
    item: dict[str, Any] = {"ruling": ruling, "user_instruction": quote}
    supersedes = _uuids(args, "supersedes")
    if supersedes:
        item["supersedes"] = supersedes
    return task_history.checkpoint(
        cur,
        _uuid(args, "task_id"),
        actor=ACTOR,
        expect_updated_at=_when(args.get("expect_updated_at"), "expect_updated_at"),
        rulings=[item],
    )


def task_ruling_withdraw(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return task_history.checkpoint(
        cur,
        _uuid(args, "task_id"),
        actor=ACTOR,
        expect_updated_at=_when(args.get("expect_updated_at"), "expect_updated_at"),
        withdraw_rulings=[
            {
                "ruling_id": _uuid(args, "ruling_id"),
                "user_instruction": _text(args, "user_instruction"),
            }
        ],
    )


def task_ruling_settle(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    item: dict[str, Any] = {
        "ruling_id": _uuid(args, "ruling_id"),
        "settled_in": _text(args, "settled_in"),
    }
    note = _optional(args, "note")
    if note is not None:
        item["note"] = note
    return task_history.checkpoint(
        cur,
        _uuid(args, "task_id"),
        actor=ACTOR,
        expect_updated_at=_when(args.get("expect_updated_at"), "expect_updated_at"),
        settle_rulings=[item],
    )


def task_artifact_add(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    item: dict[str, Any] = {
        "kind": _text(args, "kind"),
        "locator": _text(args, "locator"),
    }
    label = _optional(args, "label")
    if label is not None:
        item["label"] = label
    return task_history.checkpoint(
        cur,
        _uuid(args, "task_id"),
        actor=ACTOR,
        expect_updated_at=_when(args.get("expect_updated_at"), "expect_updated_at"),
        artifacts=[item],
    )


def ledger_list(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    limit = _int(args, "limit") if args.get("limit") is not None else 50
    if limit < 1 or limit > 500:
        raise MashuError("limit must be between 1 and 500")
    project_name = _optional(args, "project")
    project_id = memory_actions.project_id_named(cur, project_name)
    return {
        "entries": ledger.ledger_entries(
            cur,
            limit=limit,
            project_id=project_id,
            kind=_optional(args, "kind"),
            query=_optional(args, "query"),
        ),
        "content_limit": settings.limit(cur, "content_limit"),
    }


def pain_report(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    project_name = _optional(args, "project")
    return ledger.report_pain(
        cur,
        kind="incident",
        what=_text(args, "what"),
        prevention=_text(args, "prevention"),
        actor=ACTOR,
        project_id=memory_actions.project_id_named(cur, project_name),
        prevention_kind=_optional(args, "prevention_kind") or "rule",
        task_id=_uuid_or_none(args, "task_id"),
        violated_memory_id=_uuid_or_none(args, "violated_memory_id"),
        ignored_task_id=_uuid_or_none(args, "ignored_task_id"),
        ignored_source=_optional(args, "ignored_source"),
    )


# Settings and health


def health(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    # A rule that did not prevent a pain and a task or file whose knowledge went unused are
    # one kind of failure, and one report can name both, so the pains are counted once.
    cur.execute(
        "SELECT count(DISTINCT ledger_id) AS n FROM event_log "
        "WHERE event_type IN ('delivery_failure_suspected', 'knowledge_unused') "
        "AND created_at >= now() - interval '30 days'"
    )
    missed = cur.fetchone()["n"]
    snapshot = application.status_snapshot(cur)
    return {
        **dataclasses.asdict(snapshot),
        "missed_30d": missed,
        "capacities": {
            "always": snapshot.limits["always_capacity"],
            "worst": snapshot.limits["memory_capacity"],
            "project": snapshot.limits["project_capacity"],
            "temporary": snapshot.limits["temporary_capacity"],
            "topic": snapshot.limits["topic_capacity"],
        },
        "failure_routes": list(application.DELIVERY_FAILURE_ROUTES),
    }


def missed(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return {"pains": application.missed_knowledge(cur)}


def bootstrap_preview(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    """What a session opened in the directory given receives, without recording delivery."""
    return application.bootstrap_preview(
        cur, cwd=_text(args, "cwd"), actor=ACTOR, record_events=False, include_ids=True
    )


def project_list(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return {
        "projects": projects.list_projects(cur, include_archived=bool(args.get("include_archived")))
    }


def project_remove(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return projects.remove_project(cur, _uuid(args, "project_id"), actor=ACTOR)


def project_save(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    """Create a project, routing `path` to it when given, or rename the one `project_id` names."""
    project_id = _uuid_or_none(args, "project_id")
    name, summary = _text(args, "name"), _optional(args, "summary")
    if project_id is None:
        return projects.create_project(
            cur, name=name, summary=summary, path=_optional(args, "path"), actor=ACTOR
        )
    return projects.update_project(cur, project_id, name=name, summary=summary, actor=ACTOR)


def topic_list(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    rows = topics.list_topics(cur, include_archived=bool(args.get("include_archived")))
    for row in rows:
        row["source_text"] = topics.source_text(row.get("source"))
    return {"topics": rows, "capacity": settings.limit(cur, "topic_capacity")}


def topic_save(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return application.save_topic(
        cur,
        _uuid_or_none(args, "topic_id"),
        name=_text(args, "name"),
        trigger=_text(args, "trigger"),
        project_name=_optional(args, "project"),
        action=_optional(args, "action"),
        source=_optional(args, "source"),
        actor=ACTOR,
    )


def topic_remove(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return topics.remove_topic(cur, _uuid(args, "topic_id"), actor=ACTOR)


def route_list(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return {"routes": routing.all_routes(cur)}


def route_save(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    """Add or edit a route; no project means the directory is ignored on purpose."""
    route_id, path = _uuid_or_none(args, "route_id"), _text(args, "path")
    project_name = _optional(args, "project")
    if route_id is not None:
        return application.update_route(
            cur, route_id, path_prefix=path, project_name=project_name, actor=ACTOR
        )
    if project_name is None:
        return application.ignore_route(cur, path_prefix=path, actor=ACTOR)
    return application.set_route(cur, path_prefix=path, project_name=project_name, actor=ACTOR)


def route_remove(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    path = _text(args, "path")
    return {"removed": application.remove_route(cur, path_prefix=path, actor=ACTOR)}


def limits_get(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    """Every delivery limit, with what its share currently holds."""
    snapshot = application.status_snapshot(cur)
    cur.execute("SELECT max(char_length(content)) AS n FROM memory WHERE status = 'active'")
    content_max = cur.fetchone()["n"] or 0

    mem_totals = capacity.bootstrap_totals(cur)
    temp_totals = temporary.pushed_totals(cur)
    active_cards = tasks.active_state_costs(cur)
    active_tasks = tasks.task_list(cur, activity="active") if active_cards else []
    detail_max = max(
        (tasks.state_cost(row["task"]["name"], row["state"]) for row in active_tasks),
        default=0,
    )
    card_max = max((row["tokens"] for row in active_cards), default=0)

    project_ids: set[Any] = {
        None,
        *mem_totals["projects"].keys(),
        *temp_totals["projects"].keys(),
        *(row["project_id"] for row in active_cards),
    }
    total_max = 0
    overflow_max = 0
    project_cap = snapshot.limits["project_capacity"]
    overflow_cap = snapshot.limits["card_overflow_capacity"]
    for pid in project_ids:
        mem_cost = mem_totals["always"] + (mem_totals["projects"].get(pid, 0) if pid else 0)
        temp_cost = temp_totals["always"] + (temp_totals["projects"].get(pid, 0) if pid else 0)
        cards_for_p = [row for row in active_cards if row["project_id"] == pid] if pid else []
        seated, unseated = tasks.seat_cards(cards_for_p, project_cap)
        if unseated:
            named, _ = bootstrap._unseated_lines(unseated, overflow_cap)
            overflow_cost = pushed_cost(
                [bootstrap.UNSEATED_INSTRUCTION, *(bootstrap._unseated_text(row) for row in named)]
            )
        else:
            overflow_cost = 0
        overflow_max = max(overflow_max, overflow_cost)
        cards_cost = sum(row["tokens"] for row in seated) + overflow_cost
        total_max = max(total_max, mem_cost + temp_cost + cards_cost)

    ruling_count_max = 0
    ruling_chars_max = 0
    ruling_words_max = 0
    cur.execute(
        "SELECT to_regclass('ruling') IS NOT NULL AS has_ruling, "
        "to_regclass('ruling_settlement') IS NOT NULL "
        "AND to_regclass('ruling_supersession') IS NOT NULL AS has_outcomes"
    )
    tables = cur.fetchone()
    if tables["has_ruling"]:
        outcome_filter = (
            "AND NOT EXISTS (SELECT 1 FROM ruling_settlement s WHERE s.ruling_id = r.ruling_id) "
            "AND NOT EXISTS "
            "(SELECT 1 FROM ruling_supersession p WHERE p.supersedes_id = r.ruling_id)"
            if tables["has_outcomes"]
            else ""
        )
        cur.execute(
            f"""
            SELECT r.task_id, count(*)::int AS cnt,
                   max(char_length(r.ruling)) AS r_len,
                   max(char_length(r.user_instruction)) AS w_len
            FROM ruling r
            JOIN task t ON t.task_id = r.task_id
            WHERE t.status = 'open'
              AND NOT EXISTS (SELECT 1 FROM ruling_withdrawal w WHERE w.ruling_id = r.ruling_id)
              {outcome_filter}
            GROUP BY r.task_id
            """
        )
        for row in cur.fetchall():
            ruling_count_max = max(ruling_count_max, row["cnt"] or 0)
            ruling_chars_max = max(ruling_chars_max, row["r_len"] or 0)
            ruling_words_max = max(ruling_words_max, row["w_len"] or 0)

    usage = {
        "total_capacity": total_max,
        "always_capacity": snapshot.memory_always_tokens,
        "memory_capacity": snapshot.memory_worst_tokens,
        "topic_capacity": snapshot.topic_heaviest_tokens,
        "project_capacity": snapshot.state_worst_tokens,
        "card_overflow_capacity": overflow_max,
        "task_card_capacity": card_max,
        "task_detail_capacity": detail_max,
        "temporary_capacity": snapshot.temporary_tokens,
        "content_limit": content_max,
        "ruling_count": ruling_count_max,
        "ruling_chars": ruling_chars_max,
        "ruling_words_chars": ruling_words_max,
    }
    return {"limits": [{**row, "used": usage.get(row["name"])} for row in settings.limit_rows(cur)]}


def limits_set(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    changes = args.get("changes")
    if not isinstance(changes, dict) or not all(
        value is None or (isinstance(value, int) and not isinstance(value, bool))
        for value in changes.values()
    ):
        raise MashuError("changes maps a limit's name to a whole number, or null for its default")
    return {"limits": settings.set_limits(cur, changes, actor=ACTOR)}


def approval_get(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return {"agent_approval": settings.switch(cur, "agent_approval")}


def approval_set(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    on = args.get("agent_approval")
    if not isinstance(on, bool):
        raise MashuError("agent_approval is true or false")
    if on and not os.environ.get(APP_ENV_VAR):
        raise MashuError(
            "turning agent approval on is the user's own act: use the Settings screen of the "
            "desktop app, or run mashu approval on in a terminal"
        )
    settings.set_switch(cur, "agent_approval", on, actor=ACTOR)
    return approval_get(cur, args)


def _checkout() -> str | None:
    """The git checkout this package is installed from in editable mode, if it is one."""
    for parent in Path(__file__).resolve().parents:
        if (parent / ".git").exists() and (parent / "pyproject.toml").is_file():
            return str(parent)
    return None


def version(dsn: str | None, args: Args) -> dict[str, Any]:
    """The version the app runs, and the checkout it runs from.

    The app cannot always find the checkout from the executable it starts: on Windows, the
    mashu in ~/.local/bin is a copy, not a link into the checkout's environment. It touches no
    store, so it answers while the store is out of reach.
    """
    return {"version": __version__, "checkout": _checkout()}


def schema_status(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    return {"pending": migrate.pending(cur)}


def schema_migrate(dsn: str | None, args: Args) -> dict[str, Any]:
    """Apply every pending migration, each in a transaction of its own."""
    return {"applied": migrate.migrate(dsn)}


# Uramashu: the optional overview, added from a released uramashu.pyz

#: Where the added Uramashu is kept: per user on this machine, outside any project.
URAMASHU_SAVED = Path.home() / ".config" / "mashu" / "addons" / "uramashu.py"
#: A .pyz larger than this is not the released one; it is refused before it is opened.
URAMASHU_PYZ_LIMIT = 8 * 1024 * 1024
#: The largest __main__.py read out of the archive; the size its header claims is not trusted.
URAMASHU_MAIN_LIMIT = 256 * 1024


def _uramashu_reference() -> bytes | None:
    """The add-on's source in the checkout this code runs from, line ends made LF.

    Only the running code's own checkout is trusted, never the working directory: a .pyz is
    accepted when its __main__.py is exactly this file, so nothing downloaded is ever run.
    """
    checkout = _checkout()
    if checkout is None or Path(checkout) / "src" / "mashu" != Path(__file__).resolve().parent:
        return None
    try:
        source = Path(checkout) / "uramashu" / "__main__.py"
        return source.read_bytes().replace(b"\r\n", b"\n") or None
    except OSError:
        return None


def _uramashu_saved() -> bytes | None:
    try:
        with URAMASHU_SAVED.open("rb") as stream:
            return stream.read(URAMASHU_MAIN_LIMIT + 1)
    except OSError:
        return None


def uramashu_status(dsn: str | None, args: Args) -> dict[str, Any]:
    """Whether Uramashu was added, and whether this Mashu can still use it. Reads no store.

    reason is null when usable, else "none" (not added), "unavailable" (this Mashu runs from
    no checkout to check it against), or "outdated" (it no longer matches this Mashu).
    """
    saved, reference = _uramashu_saved(), _uramashu_reference()
    if reference is None:
        reason = "unavailable"
    elif saved is None:
        reason = "none"
    elif saved != reference:
        reason = "outdated"
    else:
        reason = None
    return {"installed": saved is not None, "usable": reason is None, "reason": reason}


def _uramashu_keep(source: Path | io.BytesIO, reference: bytes) -> None:
    """Keep the __main__.py of a uramashu.pyz, if it is exactly this Mashu's own add-on.

    The archive is only read: nothing in it is extracted, imported, or run. The kept file
    replaces the earlier one in one rename, so a refused file leaves what was added before.
    """
    try:
        with zipfile.ZipFile(source) as archive:
            info = archive.getinfo("__main__.py")
            if info.file_size > URAMASHU_MAIN_LIMIT:
                raise MashuError("uramashu: the file is not uramashu.pyz")
            with archive.open(info) as member:
                text = member.read(URAMASHU_MAIN_LIMIT + 1)
    except KeyError as error:
        raise MashuError("uramashu: the file is not uramashu.pyz") from error
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, ValueError) as error:
        raise MashuError("uramashu: the file is not uramashu.pyz or is damaged") from error
    except OSError as error:
        raise MashuError(f"uramashu: cannot read the file: {error.strerror or error}") from error
    if text.replace(b"\r\n", b"\n") != reference:
        raise MashuError("uramashu: the file is not the uramashu.pyz of this Mashu's version")
    try:
        URAMASHU_SAVED.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(prefix=".uramashu-", suffix=".py", dir=URAMASHU_SAVED.parent)
    except OSError as error:
        raise MashuError(f"uramashu: cannot write {URAMASHU_SAVED}: {error}") from error
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(reference)
        os.replace(temp, URAMASHU_SAVED)
    except BaseException as error:
        Path(temp).unlink(missing_ok=True)
        if isinstance(error, OSError):
            raise MashuError(f"uramashu: cannot write {URAMASHU_SAVED}: {error}") from error
        raise


def _uramashu_needs_reference() -> bytes:
    reference = _uramashu_reference()
    if reference is None:
        raise MashuError("uramashu: this Mashu does not run from a checkout to check it against")
    return reference


def uramashu_add(dsn: str | None, args: Args) -> dict[str, Any]:
    """Add Uramashu from a uramashu.pyz the user chose, for a machine that cannot download it."""
    source = Path(_text(args, "path")).expanduser()
    reference = _uramashu_needs_reference()
    try:
        if not source.is_file():
            raise MashuError("uramashu: the file is not uramashu.pyz")
        size = source.stat().st_size
    except OSError as error:
        raise MashuError(f"uramashu: cannot read {source}: {error.strerror or error}") from error
    if size > URAMASHU_PYZ_LIMIT:
        raise MashuError("uramashu: the file is too large to be uramashu.pyz")
    _uramashu_keep(source, reference)
    return uramashu_status(dsn, args)


#: The origins a release can come from, as tools/update.sh reads them.
_GITHUB_ORIGIN = re.compile(
    r"^(https://([^@/]+@)?github\.com/|ssh://git@github\.com/|git@github\.com:)"
    r"([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)$"
)
#: Where releases come from when origin is not on GitHub, as tools/update.sh does.
URAMASHU_DEFAULT_REPOSITORY = "unknowns53/mashu"
#: A download is given up after about this many seconds: the app's other requests wait on
#: the same pipe meanwhile.
URAMASHU_DOWNLOAD_SECONDS = 30


def _uramashu_repository(checkout: str) -> str:
    """owner/repo of the checkout's origin on GitHub; the URL never comes from the window."""
    try:
        url = subprocess.run(
            ["git", "-C", checkout, "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            # On Windows git would otherwise flash a console behind the app.
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout.strip()
    except (OSError, UnicodeError, subprocess.SubprocessError):
        url = ""
    url = url.removesuffix("/").removesuffix(".git")
    match = _GITHUB_ORIGIN.match(url)
    if match is None:
        return URAMASHU_DEFAULT_REPOSITORY
    slug = match.group(3)
    if any(part.strip(".") == "" for part in slug.split("/")):
        return URAMASHU_DEFAULT_REPOSITORY
    return slug


def _uramashu_download(url: str) -> bytes:
    deadline = time.monotonic() + URAMASHU_DOWNLOAD_SECONDS
    request = urllib.request.Request(url, headers={"User-Agent": "mashu-desktop"})
    chunks: list[bytes] = []
    size = 0
    try:
        with urllib.request.urlopen(request, timeout=URAMASHU_DOWNLOAD_SECONDS / 2) as reply:
            while chunk := reply.read1(64 * 1024):
                size += len(chunk)
                if size > URAMASHU_PYZ_LIMIT:
                    raise MashuError("uramashu: the file is too large to be uramashu.pyz")
                if time.monotonic() > deadline:
                    raise MashuError("uramashu: the download took too long; try again")
                chunks.append(chunk)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise MashuError(f"uramashu: no uramashu.pyz is released at {url}") from error
        raise MashuError(f"uramashu: cannot download {url}: HTTP {error.code}") from error
    except (http.client.HTTPException, OSError) as error:
        reason = getattr(error, "reason", None) or error
        raise MashuError(f"uramashu: cannot download {url}: {reason}") from error
    return b"".join(chunks)


def uramashu_install(dsn: str | None, args: Args) -> dict[str, Any]:
    """Download the uramashu.pyz released with this very version, check it, and keep it.

    Only the checkout's own GitHub repository and the running version name the file, so a
    beta installs the beta's add-on and nothing from the window can point elsewhere. A
    failed download changes nothing and can be tried again.
    """
    reference, checkout = _uramashu_needs_reference(), _checkout()
    if checkout is None:
        raise MashuError("uramashu: this Mashu does not run from a checkout to check it against")
    url = (
        f"https://github.com/{_uramashu_repository(checkout)}/releases/download/"
        f"v{__version__}/uramashu.pyz"
    )
    data = _uramashu_download(url)
    _uramashu_keep(io.BytesIO(data), reference)
    return uramashu_status(dsn, args)


def uramashu_remove(dsn: str | None, args: Args) -> dict[str, Any]:
    """Delete the copy this app kept, and only that: a .pyz the user downloaded stays."""
    try:
        URAMASHU_SAVED.unlink(missing_ok=True)
    except OSError as error:
        raise MashuError(f"uramashu: cannot remove {URAMASHU_SAVED}: {error}") from error
    return uramashu_status(dsn, args)


def uramashu_tasks(cur: psycopg.Cursor, args: Args) -> dict[str, Any]:
    """Every open task as the added Uramashu shapes it.

    The kept bytes are read once, compared with the checkout's, and that same compared copy
    is what runs, under a name that is not __main__ so its command line never starts. Nothing
    is cached, so a removed or outdated add-on stops at the next read.
    """
    saved, reference = _uramashu_saved(), _uramashu_reference()
    if saved is None:
        raise MashuError("uramashu: not added")
    if reference is None or saved != reference:
        raise MashuError("uramashu: the added Uramashu does not match this Mashu; add it again")
    namespace: dict[str, Any] = {"__name__": "mashu_uramashu_addon"}
    exec(compile(saved, str(URAMASHU_SAVED), "exec", dont_inherit=True), namespace)
    shape = namespace["_task"]
    return {"tasks": [shape(row) for row in tasks.task_list(cur, activity="open")]}


Operation = Callable[[psycopg.Cursor, Args], dict[str, Any]]

OPERATIONS: dict[str, Operation] = {
    "status": status,
    "home": home,
    "choices": choices,
    "review.list": review_list,
    "review.admit": review_admit,
    "review.to_temporary": review_to_temporary,
    "review.revise": review_revise,
    "review.decline": review_decline,
    "review.defer": review_defer,
    "review.undefer": review_undefer,
    "change.list": change_list,
    "change.reason": change_reason,
    "change.edit": change_edit,
    "change.decline": _change_decision("declined"),
    "change.withdraw": _change_decision("withdrawn"),
    "memory.list": memory_list,
    "memory.get": memory_get,
    "memory.remember": memory_remember,
    "memory.revise": memory_revise,
    "memory.add_reason": memory_add_reason,
    "memory.restore": memory_restore,
    "memory.retire": memory_retire,
    "memory.delivery": memory_delivery,
    "memory.to_temporary": memory_to_temporary,
    "temporary.add": temporary_add,
    "temporary.revise": temporary_revise,
    "temporary.end": temporary_end,
    "temporary.to_memory": temporary_to_memory,
    "work.tasks": work_tasks,
    "work.projects": work_projects,
    "task.create": task_create,
    "task.update": task_update,
    "task.accept": task_accept,
    "task.close": task_close,
    "task.keep": task_keep,
    "task.renew": task_renew,
    "task.pause": task_pause,
    "task.reopen": task_reopen,
    "task.ruling_add": task_ruling_add,
    "task.ruling_withdraw": task_ruling_withdraw,
    "task.ruling_settle": task_ruling_settle,
    "task.artifact_add": task_artifact_add,
    "ledger.list": ledger_list,
    "pain.report": pain_report,
    "settings.health": health,
    "settings.missed": missed,
    "settings.bootstrap": bootstrap_preview,
    "project.list": project_list,
    "project.save": project_save,
    "project.remove": project_remove,
    "topic.list": topic_list,
    "topic.save": topic_save,
    "topic.remove": topic_remove,
    "route.list": route_list,
    "route.save": route_save,
    "route.remove": route_remove,
    "limits.get": limits_get,
    "limits.set": limits_set,
    "approval.get": approval_get,
    "approval.set": approval_set,
    "schema.status": schema_status,
    "uramashu.tasks": uramashu_tasks,
}

#: Operations that open their own transactions, or need none, given the connection string.
OWN_TRANSACTIONS: dict[str, Callable[[str | None, Args], dict[str, Any]]] = {
    "version": version,
    "change.apply": change_apply,
    "schema.migrate": schema_migrate,
    "uramashu.status": uramashu_status,
    "uramashu.add": uramashu_add,
    "uramashu.install": uramashu_install,
    "uramashu.remove": uramashu_remove,
}

#: The operations that only read, run in a READ ONLY transaction.
READS = frozenset(
    {
        "status",
        "home",
        "choices",
        "review.list",
        "change.list",
        "memory.list",
        "memory.get",
        "work.tasks",
        "work.projects",
        "settings.health",
        "settings.missed",
        "settings.bootstrap",
        "project.list",
        "topic.list",
        "route.list",
        "ledger.list",
        "limits.get",
        "approval.get",
        "version",
        "schema.status",
        "uramashu.status",
        "uramashu.tasks",
    }
)


#: How many reads of one batch run at once, each on a kept connection of its own.
BATCH_WIDTH = 4


def answer(
    dsn: str | None,
    line: str,
    kept: db.KeptConnection | None = None,
    readers: Sequence[db.KeptConnection] = (),
) -> dict[str, Any]:
    """The reply to one request line, on `kept` when the caller holds a connection.

    A `batch` request carries several requests and is answered with their replies in order.
    When all of them only read, they run at once on `readers`: the app sends what one page
    needs together, and against a distant store each request is mostly waiting.
    """
    try:
        request = json.loads(line)
    except json.JSONDecodeError as error:
        return {"id": None, "ok": False, "error": f"not JSON: {error}"}
    if not isinstance(request, dict):
        return {"id": None, "ok": False, "error": "a request must be a JSON object"}
    if request.get("op") != "batch":
        return _answer(dsn, request, kept)
    calls = (request.get("args") or {}).get("calls")
    if not isinstance(calls, list) or not all(isinstance(call, dict) for call in calls):
        return {"id": request.get("id"), "ok": False, "error": "calls must be a list of requests"}
    requests = [{**call, "id": index} for index, call in enumerate(calls)]
    if len(readers) > 1 and len(requests) > 1 and all(r.get("op") in READS for r in requests):
        with ThreadPoolExecutor(max_workers=min(len(readers), len(requests))) as pool:
            replies = list(
                pool.map(
                    lambda pair: _answer(dsn, pair[1], readers[pair[0] % len(readers)]),
                    enumerate(requests),
                )
            )
    else:
        replies = [_answer(dsn, each, kept) for each in requests]
    return {"id": request.get("id"), "ok": True, "result": {"replies": replies}}


def _answer(
    dsn: str | None, request: dict[str, Any], kept: db.KeptConnection | None
) -> dict[str, Any]:
    request_id, op = request.get("id"), request.get("op")
    if op not in OPERATIONS and op not in OWN_TRANSACTIONS:
        return {"id": request_id, "ok": False, "error": f"unknown op {op!r}"}
    args = request.get("args") or {}
    if not isinstance(args, dict):
        return {"id": request_id, "ok": False, "error": "args must be a JSON object"}
    try:
        if op in OWN_TRANSACTIONS:
            result = OWN_TRANSACTIONS[op](dsn, args)
        elif kept is not None:
            try:
                with kept.transaction(read_only=op in READS) as cur:
                    result = OPERATIONS[op](cur, args)
            except psycopg.OperationalError:
                # A store that dropped the kept connection fails the first statement; a read
                # changed nothing, so it is run once more on a new connection.
                if op not in READS:
                    raise
                with kept.transaction(read_only=True) as cur:
                    result = OPERATIONS[op](cur, args)
        else:
            opened = db.read_only if op in READS else db.transaction
            with opened(dsn) as cur:
                result = OPERATIONS[op](cur, args)
    except MashuError as error:
        return {"id": request_id, **_failure(error)}
    except psycopg.Error as error:
        return {"id": request_id, "ok": False, "error": f"database: {error}".strip()}
    return {"id": request_id, "ok": True, "result": _plain(result)}


def serve(dsn: str | None, source: TextIO | None = None, sink: TextIO | None = None) -> int:
    """Answer requests until the app closes the pipe."""
    if source is None:
        sys.stdin.reconfigure(encoding="utf-8")
        source = sys.stdin
    if sink is None:
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
        sink = sys.stdout
    # The app sends every request down one pipe, so one connection serves them all; the
    # others are opened only when a batch of reads first needs them.
    readers = [db.KeptConnection(dsn) for _ in range(BATCH_WIDTH)]
    kept = readers[0]
    try:
        for line in source:
            if not line.strip():
                continue
            reply = answer(dsn, line, kept, readers)
            sink.write(json.dumps(reply, ensure_ascii=False, default=str) + "\n")
            sink.flush()
    finally:
        for each in readers:
            each.close()
    return 0
