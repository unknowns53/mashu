"""Manage candidate memories awaiting human review."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from mashu import approvals, capacity, config, db, events, match, redact, settings, topics
from mashu.errors import MashuError, RefusedError

KINDS = ("incident", "rederivation", "user_explicit", "proposed")

#: What the ledger records when an agent carries an instruction in (5.1).
#: Every wording this account has had starts so, and readers match on it to skip it.
CLAIMED_START = "a user instruction carried by an agent"
CLAIMED_WHAT = CLAIMED_START
PROPOSED_WHAT = "a successor an agent drafted for its own replace proposal, not a user instruction"
#: The line under the reason that holds the user's words as the agent quoted them.
QUOTE_PREFIX = "the user's words as the agent quoted them: "

#: What an agent is told when the instruction it carries repeats something already withdrawn.
_TOMBSTONE_NOTE = (
    "this repeats retired memory; the candidate carries each retirement kind, reason, and "
    "successor or destination. Invalidated and legacy conflicts require an explicit instruction "
    "that addresses those conflicts before admission."
)


def validate_evidence(cur: psycopg.Cursor, evidence: list[UUID]) -> None:
    """Refuse evidence that names nothing, in Python before the trigger does."""
    if not evidence:
        raise MashuError("a nomination without evidence is a suggestion, and those are not kept")
    if any(item is None for item in evidence):
        raise MashuError("evidence contains a NULL element")
    cur.execute("SELECT ledger_id FROM ledger WHERE ledger_id = ANY(%s)", (list(evidence),))
    present = {row["ledger_id"] for row in cur.fetchall()}
    missing = [item for item in evidence if item not in present]
    if missing:
        named = ", ".join(str(item) for item in missing)
        raise MashuError(f"evidence names ledger rows that do not exist: {named}")


def create_nomination(
    cur: psycopg.Cursor,
    *,
    content: str,
    kind: str,
    evidence: list[UUID],
    actor: str,
    project_id: UUID | None = None,
    conflicts: list[UUID] | None = None,
) -> dict[str, Any]:
    """File a candidate. The evidence array is why it is allowed to be one."""
    if kind not in KINDS:
        raise MashuError(f"unknown nomination kind '{kind}' (expected one of {', '.join(KINDS)})")
    validate_evidence(cur, list(evidence))
    cur.execute(
        """
        INSERT INTO nomination (content, project_id, kind, evidence, conflicts, created_by)
        VALUES (%s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (content, project_id, kind, list(evidence), list(conflicts or []) or None, actor),
    )
    row = cur.fetchone()
    snapshot = _conflict_snapshot(cur, list(conflicts or []))
    cur.execute(
        "UPDATE nomination SET conflict_snapshot = %s WHERE nomination_id = %s RETURNING *",
        (Jsonb(snapshot), row["nomination_id"]),
    )
    row = cur.fetchone()
    events.record(
        cur,
        "nomination_created",
        actor,
        nomination_id=row["nomination_id"],
        detail={
            "kind": kind,
            "version": row["version"],
            "evidence": [str(e) for e in evidence],
            "conflicts": [str(c) for c in conflicts or []],
        },
    )
    return row


def add_evidence(
    cur: psycopg.Cursor,
    nomination_id: UUID,
    ledger_id: UUID,
    *,
    actor: str,
    conflicts: list[UUID] | None = None,
) -> dict[str, Any] | None:
    """Put a fresh pain under a candidate that is already waiting for it."""
    cur.execute("SELECT * FROM nomination WHERE nomination_id = %s FOR UPDATE", (nomination_id,))
    row = cur.fetchone()
    if row is None or row["status"] != "pending":
        return None

    fresh_evidence = ledger_id not in (row["evidence"] or [])
    known = set(row["conflicts"] or [])
    fresh_conflicts = [c for c in (conflicts or []) if c not in known]
    if not fresh_evidence and not fresh_conflicts:
        return row

    cur.execute(
        """
        UPDATE nomination
        SET evidence  = CASE WHEN %(fresh)s
                             THEN array_append(evidence, %(ledger)s) ELSE evidence END,
            conflicts = CASE WHEN %(added)s::uuid[] = '{}'::uuid[] THEN conflicts
                             ELSE coalesce(conflicts, '{}'::uuid[]) || %(added)s::uuid[] END,
            deferred_at = NULL
        WHERE nomination_id = %(id)s AND status = 'pending'
        RETURNING *
        """,
        {
            "fresh": fresh_evidence,
            "ledger": ledger_id,
            "added": fresh_conflicts,
            "id": nomination_id,
        },
    )
    if cur.rowcount != 1:
        return None
    updated = cur.fetchone()
    events.record(
        cur,
        "nomination_evidence_added",
        actor,
        nomination_id=nomination_id,
        ledger_id=ledger_id if fresh_evidence else None,
        detail={
            "evidence": len(updated["evidence"]),
            "conflicts": [str(c) for c in fresh_conflicts],
            "version": updated["version"],
        },
    )
    return updated


def refresh_conflicts(
    cur: psycopg.Cursor,
    nomination_id: UUID,
    conflicts: list[UUID],
    *,
    actor: str,
) -> dict[str, Any] | None:
    """Replace the displayed conflict set with the current retired matches."""
    cur.execute("SELECT * FROM nomination WHERE nomination_id = %s FOR UPDATE", (nomination_id,))
    row = cur.fetchone()
    if row is None or row["status"] != "pending":
        return None
    current = list(dict.fromkeys(conflicts))
    snapshot = _conflict_snapshot(cur, current)
    if set(row["conflicts"] or []) == set(current) and row["conflict_snapshot"] == snapshot:
        return row
    cur.execute(
        "UPDATE nomination SET conflicts = %s, conflict_snapshot = %s "
        "WHERE nomination_id = %s RETURNING *",
        (current or None, Jsonb(snapshot), nomination_id),
    )
    updated = cur.fetchone()
    events.record(
        cur,
        "nomination_conflicts_refreshed",
        actor,
        nomination_id=nomination_id,
        detail={"conflicts": [str(item) for item in current], "version": updated["version"]},
    )
    return updated


def nominate_user_explicit(
    cur: psycopg.Cursor,
    *,
    content: str,
    actor: str,
    project_id: UUID | None = None,
    why: str | None = None,
    join_pending: bool = True,
) -> dict[str, Any]:
    """Carry an instruction an agent says it was given, as far as the queue.

    `why` becomes the ledger row's account in place of the constant one, so the reason stays
    with the evidence instead of riding in the pushed body. Without `join_pending` a similar
    pending candidate is left alone, for a caller that admits this exact content at once.
    """
    return _nominate(
        cur,
        content=content,
        actor=actor,
        project_id=project_id,
        why=why,
        join_pending=join_pending,
        stated=("claimed", "user_explicit", CLAIMED_WHAT),
    )


def nominate_proposed(
    cur: psycopg.Cursor,
    *,
    content: str,
    actor: str,
    project_id: UUID | None = None,
    why: str | None = None,
) -> dict[str, Any]:
    """Hold the successor an agent drafts for its own replace proposal.

    It never joins another candidate, because the proposal fixes this exact body for review.
    """
    return _nominate(
        cur,
        content=content,
        actor=actor,
        project_id=project_id,
        why=why,
        join_pending=False,
        stated=("proposed", "proposed", PROPOSED_WHAT),
    )


def _nominate(
    cur: psycopg.Cursor,
    *,
    content: str,
    actor: str,
    project_id: UUID | None,
    why: str | None,
    join_pending: bool,
    stated: tuple[str, str, str],
    claim: str | None = None,
) -> dict[str, Any]:
    """Write the ledger row and the candidate for a body someone stated, ledger kind first.

    `claim` is added to the ledger row's account under the reason, for the reviewer to read.
    """
    from mashu import memories

    ledger_kind, nomination_kind, default_what = stated

    why = (why or "").strip() or None
    memories.check_body(content, limit=settings.limit(cur, "content_limit"), why=why)
    verdict = redact.gate({"content": content, "why": why})
    what = "\n".join(part for part in (why or default_what, claim) if part)

    cur.execute(
        "SELECT pg_advisory_xact_lock(%s, %s)", (capacity.LOCK_NAMESPACE, capacity.LOCK_PAIN)
    )

    threshold = config.match_threshold()

    # Insert the ledger row first so nominations can cite it.
    cur.execute(
        """
        INSERT INTO ledger (kind, what, prevention, project_id, created_by)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING ledger_id
        """,
        (ledger_kind, what, content, project_id, actor),
    )
    ledger_id = cur.fetchone()["ledger_id"]
    events.record(cur, "pain_recorded", actor, ledger_id=ledger_id, detail={"kind": ledger_kind})

    result: dict[str, Any] = {
        "ledger_id": ledger_id,
        "nomination": None,
        "nomination_existing": False,
        "tombstone_conflict": False,
        "unchecked": verdict.unchecked,
    }
    if verdict.malformed:
        result["malformed"] = verdict.malformed

    # A retirement is not a veto on this path, it is something the reviewer has to be looking at.
    tombstones = match.similar_tombstones(cur, content, limit=None)
    conflicts = [row["memory_id"] for row in tombstones if row["score"] >= threshold]
    if conflicts:
        result["tombstone_conflict"] = True
        result["matches"] = {"tombstones": tombstones}
        result["note"] = _TOMBSTONE_NOTE

    waiting = match.similar_pending_nominations(cur, content, limit=1) if join_pending else []
    if waiting and waiting[0]["score"] >= threshold:
        # The candidate keeps its own body, so its conflicts are matched from that body.
        own = current_conflict_ids(cur, waiting[0]["content"])
        existing = add_evidence(
            cur, waiting[0]["nomination_id"], ledger_id, actor=actor, conflicts=own
        )
        if existing is not None:
            existing = (
                refresh_conflicts(cur, existing["nomination_id"], own, actor=actor) or existing
            )
            result["nomination"] = existing
            result["nomination_existing"] = True
            return result

    result["nomination"] = create_nomination(
        cur,
        content=content,
        kind=nomination_kind,
        evidence=[ledger_id],
        actor=actor,
        project_id=project_id,
        conflicts=conflicts,
    )
    return result


#: SQL true for a nomination `n` waiting in the queue. A replace proposal's successor is
#: decided with the proposal, so it is not one: admitting it alone would leave the old rule
#: and its successor both in force.
QUEUED = """n.status = 'pending' AND NOT EXISTS (
    SELECT 1 FROM memory_change c
    WHERE c.successor_nomination_id = n.nomination_id AND c.status = 'pending'
)"""


def pending_nominations(
    cur: psycopg.Cursor, *, include_deferred: bool = True
) -> list[dict[str, Any]]:
    """The queue, oldest first, each candidate carrying the pains it rests on."""
    cur.execute(
        f"""
        SELECT n.*, s.name AS project_name
        FROM nomination n LEFT JOIN project s ON s.project_id = n.project_id
        WHERE {QUEUED}
        {"" if include_deferred else "AND n.deferred_at IS NULL"}
        ORDER BY n.created_at, n.nomination_id
        """
    )
    rows = cur.fetchall()
    for row in rows:
        row["evidence_rows"] = _evidence_rows(cur, row["evidence"])
        row["conflict_rows"] = conflict_rows(cur, row["conflicts"])
    return rows


def deferred_count(cur: psycopg.Cursor) -> int:
    """How many pending candidates the sitting is holding back."""
    cur.execute(
        f"SELECT count(*) AS n FROM nomination n WHERE {QUEUED} AND deferred_at IS NOT NULL"
    )
    return cur.fetchone()["n"]


def _evidence_rows(cur: psycopg.Cursor, evidence: list[UUID]) -> list[dict[str, Any]]:
    """The ledger rows an evidence array names, newest first, so the latest account leads."""
    if not evidence:
        return []
    cur.execute(
        """
        SELECT ledger_id, kind, what, prevention, created_at, created_by
        FROM ledger WHERE ledger_id = ANY(%s)
        ORDER BY created_at DESC, array_position(%s, ledger_id) DESC
        """,
        (list(evidence), list(evidence)),
    )
    return cur.fetchall()


def _conflict_snapshot(cur: psycopg.Cursor, conflicts: list[UUID]) -> list[dict[str, Any]]:
    rows = conflict_rows(cur, conflicts)
    return [
        {
            "memory_id": str(row["memory_id"]),
            "retirement_kind": row.get("retirement_kind") or "legacy",
            "retire_reason": row["retire_reason"],
            "superseded_by": str(row["superseded_by"]) if row.get("superseded_by") else None,
            "relocated_to_kind": row.get("relocated_to_kind"),
            "relocated_to_id": str(row["relocated_to_id"]) if row.get("relocated_to_id") else None,
        }
        for row in sorted(rows, key=lambda item: str(item["memory_id"]))
    ]


def current_conflict_ids(cur: psycopg.Cursor, content: str) -> list[UUID]:
    """Every retired Memory that currently needs to be shown beside this body."""
    return [
        row["memory_id"]
        for row in match.similar_tombstones(cur, content, limit=None)
        if row["score"] >= config.match_threshold()
    ]


def conflict_rows(cur: psycopg.Cursor, conflicts: list[UUID] | None) -> list[dict[str, Any]]:
    """The retirements this candidate walks back into, as reasons only."""
    if not conflicts:
        return []
    cur.execute(
        """
        SELECT memory_id, retire_reason, retired_at, retirement_kind, delivery,
               superseded_by, relocated_to_kind, relocated_to_id
        FROM memory WHERE memory_id = ANY(%s)
        """,
        (list(conflicts),),
    )
    by_id = {row["memory_id"]: row for row in cur.fetchall()}
    return [by_id[c] for c in conflicts if c in by_id]


def blocking_conflicts(rows: list[dict[str, Any]]) -> list[UUID]:
    """The retirements an admission may not walk past without an instruction addressing them."""
    return [
        row["memory_id"] for row in rows if row.get("retirement_kind") in ("withdrawn", "legacy")
    ]


#: What both decision paths say when the row moved under them.
NOT_PENDING = "nomination is no longer pending"


def _require_pending(cur: psycopg.Cursor, nomination_id: UUID) -> dict[str, Any]:
    """The row, locked for this transaction, or an error saying it is decided."""
    cur.execute("SELECT * FROM nomination WHERE nomination_id = %s FOR UPDATE", (nomination_id,))
    row = cur.fetchone()
    if row is None:
        raise MashuError(f"no nomination {nomination_id}")
    if row["status"] != "pending":
        raise MashuError(f"{NOT_PENDING}: it was already {row['status']}")
    return row


def revise(
    cur: psycopg.Cursor,
    nomination_id: UUID,
    *,
    content: str,
    actor: str,
) -> dict[str, Any]:
    """Replace a pending candidate's wording without deciding it."""
    from mashu import memories

    nomination = _require_pending(cur, nomination_id)
    content = (content or "").strip()
    if not content:
        raise MashuError("a candidate cannot be empty")
    if content != nomination["content"]:
        memories.check_body(content, limit=settings.limit(cur, "content_limit"), rest=None)
    redact.gate({"content": content})
    conflict_ids = current_conflict_ids(cur, content)
    snapshot = _conflict_snapshot(cur, conflict_ids)
    cur.execute(
        """
        UPDATE nomination SET content = %s, conflicts = %s, conflict_snapshot = %s
        WHERE nomination_id = %s AND status = 'pending'
        RETURNING *
        """,
        (content, conflict_ids or None, Jsonb(snapshot), nomination_id),
    )
    if cur.rowcount != 1:
        raise MashuError(NOT_PENDING)
    row = cur.fetchone()
    events.record(
        cur,
        "nomination_revised",
        actor,
        nomination_id=nomination_id,
        detail={
            "from_chars": len(nomination["content"]),
            "to_chars": len(content),
            "conflicts": [str(item) for item in conflict_ids],
            "version": row["version"],
        },
    )
    return row


def admit(
    cur: psycopg.Cursor,
    nomination_id: UUID,
    *,
    actor: str,
    delivery: str,
    expected_version: int,
    project_id: UUID | None = None,
    project_override: bool = False,
    also_project_ids: Sequence[UUID] = (),
    topic_id: UUID | None = None,
    content: str | None = None,
    approval: dict[str, Any],
    request_id: UUID,
    exclude_memory_id: UUID | None = None,
) -> dict[str, Any]:
    """Admit one read nomination version and replay its original response for the same request."""
    cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (str(request_id),))
    cur.execute("SELECT * FROM nomination WHERE admit_request_id = %s", (request_id,))
    replay = cur.fetchone()
    extra_projects = list(dict.fromkeys(also_project_ids))
    request = approvals.json_value(
        {
            "nomination_id": str(nomination_id),
            "expected_version": expected_version,
            "delivery": delivery,
            "project_id": str(project_id) if project_id else None,
            "project_override": project_override,
            "content": content,
            "exclude_memory_id": str(exclude_memory_id) if exclude_memory_id else None,
            "approval": approval,
        }
    )
    if topic_id is not None:
        # Absent otherwise, so requests stored before topics existed still replay.
        request["topic_id"] = str(topic_id)
    if extra_projects:
        request["also_project_ids"] = [str(pid) for pid in extra_projects]
    if replay is not None:
        if replay["nomination_id"] != nomination_id or replay["admit_request"] != request:
            raise MashuError("request_id was already used for a different Memory admission")
        return replay["admit_result"]

    nomination = _require_pending(cur, nomination_id)
    # memory_changes.apply admits the successor of the proposal it applies while that proposal
    # is still pending, and names the proposal's target as exclude_memory_id.
    cur.execute(
        "SELECT target_memory_id FROM memory_change "
        "WHERE successor_nomination_id = %s AND status = 'pending'",
        (nomination_id,),
    )
    if any(row["target_memory_id"] != exclude_memory_id for row in cur.fetchall()):
        raise MashuError(
            "this nomination is the successor of a pending replace proposal and is decided with "
            "it; apply, decline, or withdraw that proposal instead"
        )
    if nomination["version"] != expected_version:
        raise MashuError(
            "nomination version changed; read the current candidate before admitting it"
        )
    from mashu import memories

    final = nomination["content"] if content is None else content
    if final != nomination["content"]:
        memories.check_body(final, limit=settings.limit(cur, "content_limit"), rest=None)
    home = (
        project_id
        if project_override
        else nomination["project_id"]
        if project_id is None
        else project_id
    )

    cur.execute(
        "SELECT pg_advisory_xact_lock(%s, %s)",
        (capacity.LOCK_NAMESPACE, capacity.LOCK_RETIREMENT),
    )

    current_conflicts = [
        row
        for row in match.similar_tombstones(cur, final, limit=None)
        if row["score"] >= config.match_threshold()
    ]
    current_ids = {row["memory_id"] for row in current_conflicts}
    current_snapshot = _conflict_snapshot(cur, [row["memory_id"] for row in current_conflicts])
    if (
        current_ids != set(nomination["conflicts"] or [])
        or current_snapshot != nomination["conflict_snapshot"]
    ):
        raise MashuError(
            "retirement conflicts changed since this nomination was read; read the updated "
            "candidate and confirm it again"
        )
    gate: dict[str, Any] = {}
    approval_source = approvals.validate(
        approval, required_conflicts=blocking_conflicts(current_conflicts), gate=gate
    )

    memories.check_delivery(delivery, home, topic_id)
    others = memories._check_other_projects(delivery, home, extra_projects)
    home = memories.delivered_project(cur, delivery, home, topic_id)

    verdict = redact.gate({"content": final})
    if verdict.unchecked:
        gate["unchecked"] = True
    if verdict.malformed:
        gate["malformed"] = verdict.malformed
    active = [
        row
        for row in match.similar_active_memories(cur, final)
        if row["score"] >= config.match_threshold() and row["memory_id"] != exclude_memory_id
    ]
    if active:
        raise MashuError(
            "a similar active Memory already exists; resolve that Memory instead of admitting "
            "another copy"
        )
    admission = capacity.check_admission(
        cur,
        content=final,
        delivery=delivery,
        project_id=home,
        exclude_memory_id=exclude_memory_id,
        topic_id=topic_id,
        also_project_ids=others if others else None,
    )
    if not admission["ok"]:
        raise RefusedError(admission["refusal"])

    cur.execute(
        """
        INSERT INTO memory
            (content, project_id, delivery, topic_id, evidence, created_by)
        VALUES (%s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (final, home, delivery, topic_id, list(nomination["evidence"]), actor),
    )
    memory = cur.fetchone()
    if others:
        memories._write_other_projects(cur, memory["memory_id"], others, actor=actor)
    elif exclude_memory_id is not None and delivery == "project":
        # A successor in its predecessor's home project keeps reaching the projects it reached;
        # capacity.check_admission above weighed it there.
        if db.has_table(cur, "memory_project"):
            cur.execute(
                """
                INSERT INTO memory_project (memory_id, project_id, created_by)
                SELECT %s, ms.project_id, %s
                FROM memory_project ms JOIN memory m ON m.memory_id = ms.memory_id
                WHERE ms.memory_id = %s AND m.delivery = 'project' AND m.project_id = %s
                """,
                (memory["memory_id"], actor, exclude_memory_id, home),
            )
    cur.execute(
        "INSERT INTO memory_revision (memory_id, content, actor, note) VALUES (%s, %s, %s, %s)",
        (memory["memory_id"], final, actor, f"admitted from nomination {nomination_id}"),
    )
    result = {**approvals.json_value(memory), **gate}
    cur.execute(
        """
        UPDATE nomination
        SET status = 'admitted', memory_id = %s, decided_by = %s, decided_at = now(),
            approval_source = %s, admit_request_id = %s, admit_request = %s,
            admit_result = %s
        WHERE nomination_id = %s AND status = 'pending'
        """,
        (
            memory["memory_id"],
            actor,
            Jsonb(approval_source),
            request_id,
            Jsonb(request),
            Jsonb(result),
            nomination_id,
        ),
    )
    if cur.rowcount != 1:
        raise MashuError(NOT_PENDING)

    events.record(
        cur,
        "memory_created",
        actor,
        memory_id=memory["memory_id"],
        nomination_id=nomination_id,
        detail={
            "delivery": delivery,
            "approval_source": approval_source,
            **({"also_project_ids": [str(pid) for pid in others]} if others else {}),
            **({"topic_id": str(topic_id)} if topic_id is not None else {}),
        },
    )
    events.record(
        cur,
        "nomination_admitted",
        actor,
        memory_id=memory["memory_id"],
        nomination_id=nomination_id,
        detail={"approval_source": approval_source, "request_id": str(request_id)},
    )
    return result


#: Why a one-call remember stopped at the queue instead of admitting.
_STOP_EXISTING = (
    "this content joined an already pending candidate whose body and evidence you have not "
    "read, so nothing was admitted. Read the returned nomination; if the user's instruction "
    "covers it, call memory_admit with its nomination_id and nomination version."
)
_STOP_CONFLICT = (
    "this content repeats Memory retired as withdrawn or legacy, so nothing was admitted. "
    "Show the user the returned conflicts; if they address them, call memory_admit with the "
    "nomination_id, nomination version, conflict_ids, and conflict_instruction."
)


def remember_explicit(
    cur: psycopg.Cursor,
    *,
    content: str,
    actor: str,
    approval: dict[str, Any],
    request_id: UUID,
    project_id: UUID | None = None,
    delivery: str | None = None,
    topic_id: UUID | None = None,
    new_topic: dict[str, Any] | None = None,
    why: str | None = None,
) -> dict[str, Any]:
    """Nominate an instruction the agent carries and admit it at once when nothing needs reading.

    A stop keeps the ledger row and nomination, as memory_nominate would, so the agent can
    continue with an admission by id; a resend of its request_id answers with the same stop.
    Any other refusal propagates and writes nothing.
    `new_topic` (name, trigger, project_id) is opened only on the way to admitting, so a stop
    or a refusal leaves no empty topic behind.
    """
    filed = topic_id or new_topic
    chosen_delivery = delivery or ("topic" if filed else "project" if project_id else "always")
    settings = {
        "actor": actor,
        "delivery": chosen_delivery,
        "project_id": project_id,
        "project_override": True,
        "topic_id": topic_id,
        "approval": approval,
        "request_id": request_id,
    }

    # The nomination a first call created is no longer pending, so a replay has to find it
    # before nominating again or it would file a second candidate for the same request.
    cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (str(request_id),))
    cur.execute("SELECT * FROM nomination WHERE admit_request_id = %s", (request_id,))
    replay = cur.fetchone()
    if replay is not None:
        if replay["content"] != content:
            raise MashuError("request_id was already used for a different Memory admission")
        memory = admit(
            cur,
            replay["nomination_id"],
            expected_version=replay["admit_request"]["expected_version"],
            **settings,
        )
        verdict = redact.check({"content": content})
        gate = {"unchecked": verdict.unchecked}
        if verdict.malformed:
            gate["malformed"] = verdict.malformed
        return _remembered(memory, replay, replay["evidence"][0], gate)

    # A stop admits nothing, so its request_id is kept on the event it leaves instead.
    request = approvals.json_value(
        {
            "content": content,
            "project_id": project_id,
            "delivery": delivery,
            "topic_id": topic_id,
            "new_topic": new_topic,
            "why": why,
            "approval": approval,
        }
    )
    cur.execute(
        "SELECT detail FROM event_log WHERE event_type = %s AND detail->>'request_id' = %s",
        (_STOPPED_EVENT, str(request_id)),
    )
    stopped = cur.fetchone()
    if stopped is not None:
        if stopped["detail"]["request"] != request:
            raise MashuError("request_id was already used for a different Memory admission")
        return stopped["detail"]["response"]

    nominated = nominate_user_explicit(
        cur, content=content, actor=actor, project_id=project_id, why=why
    )
    nomination = nominated["nomination"]
    if nominated["nomination_existing"]:
        return _stop(
            cur,
            {"admitted": False, "stopped": _STOP_EXISTING, **nominated},
            request_id=request_id,
            request=request,
            actor=actor,
        )
    blocking = blocking_conflicts(conflict_rows(cur, nomination["conflicts"]))
    if not approvals.acknowledges_conflicts(approval, blocking):
        return _stop(
            cur,
            {"admitted": False, "stopped": _STOP_CONFLICT, **nominated},
            request_id=request_id,
            request=request,
            actor=actor,
        )

    if new_topic is not None:
        settings["topic_id"] = topics.open_instructed(
            cur, new_topic, approval=approval, actor=actor
        )
    memory = admit(
        cur, nomination["nomination_id"], expected_version=nomination["version"], **settings
    )
    gate = {key: nominated[key] for key in ("unchecked", "malformed") if key in nominated}
    return _remembered(memory, nomination, nominated["ledger_id"], gate)


_STOPPED_EVENT = "remember_stopped"


def _stop(
    cur: psycopg.Cursor,
    answer: dict[str, Any],
    *,
    request_id: UUID,
    request: dict[str, Any],
    actor: str,
) -> dict[str, Any]:
    events.record(
        cur,
        _STOPPED_EVENT,
        actor,
        ledger_id=answer["ledger_id"],
        nomination_id=answer["nomination"]["nomination_id"],
        detail={
            "request_id": str(request_id),
            "request": request,
            "response": approvals.json_value(answer),
        },
    )
    return answer


def _remembered(
    memory: dict[str, Any],
    nomination: dict[str, Any],
    ledger_id: UUID,
    gate: dict[str, Any],
) -> dict[str, Any]:
    # Built only from rows an admission freezes, so a replay answers exactly as the first call.
    return {
        "admitted": True,
        "memory": memory,
        "nomination_id": nomination["nomination_id"],
        "ledger_id": ledger_id,
        "conflicts": nomination["conflict_snapshot"],
        **gate,
    }


def file_instructed(
    cur: psycopg.Cursor,
    *,
    content: str,
    actor: str,
    approval: dict[str, Any],
    project_id: UUID | None = None,
    why: str | None = None,
) -> dict[str, Any]:
    """Queue a rule an agent says the user asked to keep, for the user to admit in review.

    The server cannot tell whether the user said the quoted words or meant them as a standing
    rule, so an agent's call never makes Memory: the quote and its conversation reference go
    into the ledger row the review shows as evidence, and only the user's admission decides.
    """
    source = approvals.validate(approval)
    claim = f"{QUOTE_PREFIX}{source['instruction']}"
    if source.get("conversation_ref"):
        claim += f" ({source['conversation_ref']})"
    nominated = _nominate(
        cur,
        content=content,
        actor=actor,
        project_id=project_id,
        why=why,
        join_pending=True,
        stated=("claimed", "user_explicit", CLAIMED_WHAT),
        claim=claim,
    )
    return {"queued": True, "note": _QUEUED_NOTE, **nominated}


#: What an agent is told after filing, so it does not report the rule as remembered.
_QUEUED_NOTE = (
    "not Memory yet: the candidate waits in the user's review queue, and only the user admits "
    "it. Tell the user it is waiting for their review; do not say it was remembered."
)


def decline(cur: psycopg.Cursor, nomination_id: UUID, *, actor: str, reason: str) -> dict[str, Any]:
    """Turn a candidate down, on the record."""
    _require_pending(cur, nomination_id)
    if not reason or not reason.strip():
        raise MashuError("declining needs a reason: the next report of this pain will read it")
    verdict = redact.gate({"reason": reason})
    cur.execute(
        """
        UPDATE nomination
        SET status = 'declined', decision_reason = %s, decided_by = %s, decided_at = now()
        WHERE nomination_id = %s AND status = 'pending'
        RETURNING *
        """,
        (reason, actor, nomination_id),
    )
    if cur.rowcount != 1:
        raise MashuError(NOT_PENDING)
    row = cur.fetchone()
    events.record(
        cur,
        "nomination_declined",
        actor,
        nomination_id=nomination_id,
        detail={"reason": reason},
    )
    row["unchecked"] = verdict.unchecked
    if verdict.malformed:
        row["malformed"] = verdict.malformed
    return row


def defer(cur: psycopg.Cursor, nomination_id: UUID, *, actor: str, reason: str) -> dict[str, Any]:
    """Put a candidate off, on the record, without deciding it."""
    _require_pending(cur, nomination_id)
    if not reason or not reason.strip():
        raise MashuError("putting a candidate off needs a reason: it is all the next reader gets")
    verdict = redact.gate({"reason": reason})
    cur.execute(
        """
        UPDATE nomination
        SET deferred_at = now(), defer_reason = %s
        WHERE nomination_id = %s AND status = 'pending'
        RETURNING *
        """,
        (reason, nomination_id),
    )
    if cur.rowcount != 1:
        raise MashuError(NOT_PENDING)
    row = cur.fetchone()
    events.record(
        cur,
        "nomination_deferred",
        actor,
        nomination_id=nomination_id,
        detail={"reason": reason},
    )
    row["unchecked"] = verdict.unchecked
    if verdict.malformed:
        row["malformed"] = verdict.malformed
    return row


def undefer(cur: psycopg.Cursor, nomination_id: UUID, *, actor: str) -> dict[str, Any]:
    """Return a postponed candidate to the ready queue."""
    row = _require_pending(cur, nomination_id)
    if row["deferred_at"] is None:
        raise MashuError("candidate is not deferred")
    cur.execute(
        """
        UPDATE nomination
        SET deferred_at = NULL, defer_reason = NULL
        WHERE nomination_id = %s AND status = 'pending'
        RETURNING *
        """,
        (nomination_id,),
    )
    if cur.rowcount != 1:
        raise MashuError(NOT_PENDING)
    updated = cur.fetchone()
    events.record(cur, "nomination_undeferred", actor, nomination_id=nomination_id)
    return updated
