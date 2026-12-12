"""Propose and apply reviewed changes to existing memories."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, get_args
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from mashu import (
    approvals,
    capacity,
    config,
    events,
    match,
    memories,
    nominations,
    redact,
    settings,
    topics,
)
from mashu.errors import (
    ChangedSinceReadError,
    MalformedRequestError,
    MashuError,
    OverLimit,
    RetiredConflictError,
)

Operation = Literal["retire", "replace", "restore", "redeliver"]
#: The kinds a proposal may set. `legacy` marks rows retired before kinds existed, so only a
#: proposal that already carries it may keep it.
RetirementKind = Literal["withdrawn", "superseded", "relocated"]
EvidenceKind = Literal["ledger", "trace", "artifact"]

OPERATIONS: tuple[str, ...] = get_args(Operation)
RETIREMENT_KINDS: tuple[str, ...] = get_args(RetirementKind)
EVIDENCE_KINDS: tuple[str, ...] = get_args(EvidenceKind)
BLOCKING_KINDS = ("withdrawn", "legacy")
OBSERVATION_LIMIT = 2000
EVIDENCE_SHAPE = "kind 'ledger' or 'trace' with id, or kind 'artifact' with ref, plus observation"
#: A user's words have no ledger row or trace of their own, so they are cited as an artifact.
CONVERSATION_EVIDENCE = (
    "cite what the user said in this conversation as kind 'artifact' with ref naming the "
    "conversation, and quote their words in observation"
)

#: The optional fields each operation takes; any other one given is a mistake to report.
_TAKES = {
    "retire": {"retirement_kind", "retire_reason", "relocated_to_kind", "relocated_to_id"},
    "replace": {
        "retirement_kind",
        "retire_reason",
        "successor_nomination_id",
        "successor_nomination_version",
        "successor_settings",
    },
    "restore": {"restore_reason"},
    "redeliver": {"successor_settings"},
}


def _current(cur: psycopg.Cursor, memory_id: UUID) -> dict[str, Any]:
    cur.execute(
        """
        SELECT m.*, r.revision_id
        FROM memory m
        LEFT JOIN LATERAL (
            SELECT revision_id FROM memory_revision
            WHERE memory_id = m.memory_id AND content = m.content
            ORDER BY created_at DESC, revision_id DESC LIMIT 1
        ) r ON true
        WHERE m.memory_id = %s
        """,
        (memory_id,),
    )
    row = cur.fetchone()
    if row is None:
        raise MashuError(f"no memory {memory_id}")
    if row["revision_id"] is None:
        raise MashuError(f"memory {memory_id} has no recorded revision")
    return row


def _current_conflicts(
    cur: psycopg.Cursor, content: str, *, exclude_memory_id: UUID | None = None
) -> list[dict[str, Any]]:
    rows = match.similar_tombstones(cur, content, exclude=exclude_memory_id, limit=None)
    return [row for row in rows if row["score"] >= config.match_threshold()]


def _conflict_snapshot(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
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


def _successor_snapshot(row: dict[str, Any]) -> dict[str, Any]:
    return approvals.json_value(
        {
            "version": row["version"],
            "content": row["content"],
            "project_id": row["project_id"],
            "kind": row["kind"],
            "evidence": row["evidence"],
            "conflicts": row["conflicts"] or [],
            "conflict_snapshot": row["conflict_snapshot"],
        }
    )


_SETTING_KEYS = {"delivery", "project_id"}
_TOPIC_KEYS = {"topic", "topic_trigger"}


def _successor_settings(
    cur: psycopg.Cursor,
    target: dict[str, Any],
    requested: dict[str, Any] | None,
) -> dict[str, Any]:
    if requested is None:
        return stored_settings_of_memory(cur, target)
    if (
        not isinstance(requested, dict)
        or not _SETTING_KEYS <= set(requested)
        or not set(requested) <= _SETTING_KEYS | _TOPIC_KEYS
    ):
        raise MashuError(
            "successor_settings must specify delivery and project_id together, "
            "plus topic for delivery 'topic' and topic_trigger when that topic is new"
        )
    delivery = requested["delivery"]
    if delivery not in memories.DELIVERIES:
        raise MashuError(f"successor delivery must be one of {', '.join(memories.DELIVERIES)}")
    project_id = requested["project_id"]
    if project_id is not None:
        try:
            project_id = UUID(str(project_id))
        except (ValueError, TypeError, AttributeError) as error:
            raise MashuError("successor project_id must be a Project UUID or null") from error
        cur.execute("SELECT 1 FROM project WHERE project_id = %s", (project_id,))
        if cur.fetchone() is None:
            raise MashuError(f"no successor project {project_id}")
    if delivery == "project" and project_id is None:
        raise MashuError("successor delivery 'project' needs a project_id")
    settings: dict[str, Any] = {
        "delivery": delivery,
        "project_id": project_id,
        "topic_id": None,
        "topic_name": None,
        "topic_trigger": None,
    }
    name = requested.get("topic")
    trigger = requested.get("topic_trigger")
    if delivery != "topic":
        if name is not None or trigger is not None:
            raise MashuError("successor topic only applies to topic delivery")
        return settings
    if not isinstance(name, str) or not name.strip():
        raise MashuError("successor delivery 'topic' needs a topic name")
    topic = topics.get_topic(cur, name)
    if topic is None and trigger is not None:
        # Applying the proposal opens the topic, so the reviewer reads what it will say.
        new_name, new_trigger = topics.validate_new(name, trigger)
        settings.update(topic_name=new_name, topic_trigger=new_trigger)
        return settings
    if topic is not None and trigger is not None:
        raise MashuError(
            f"topic '{topic['name']}' already exists; omit topic_trigger to file under it"
        )
    if topic is None:
        raise topics.unknown(cur, name)
    topic = topics.require_topic(cur, name)
    if project_id is not None and project_id != topic["project_id"]:
        raise MashuError(
            f"topic '{topic['name']}' is read in "
            f"{topic['project_name'] or 'every session'}; a topic Memory takes its topic's "
            "project, so pass that project_id or null"
        )
    settings.update(
        project_id=topic["project_id"], topic_id=topic["topic_id"], topic_name=topic["name"]
    )
    return settings


def stored_settings_of_memory(cur: psycopg.Cursor, memory: dict[str, Any]) -> dict[str, Any]:
    """A Memory's current delivery settings in the shape a proposal stores them."""
    name = None
    if memory["topic_id"] is not None:
        cur.execute("SELECT name FROM topic WHERE topic_id = %s", (memory["topic_id"],))
        name = cur.fetchone()["name"]
    return {
        "delivery": memory["delivery"],
        "project_id": memory["project_id"],
        "topic_id": memory["topic_id"],
        "topic_name": name,
        "topic_trigger": None,
    }


def requested_settings(row: dict[str, Any]) -> dict[str, Any] | None:
    """The successor_settings argument that proposes a stored proposal's settings again."""
    if row["successor_delivery"] is None:
        return None
    settings: dict[str, Any] = {
        "delivery": row["successor_delivery"],
        "project_id": row["successor_project_id"],
    }
    if row["successor_topic_name"] is not None:
        settings["topic"] = row["successor_topic_name"]
    if row["successor_topic_trigger"] is not None:
        settings["topic_trigger"] = row["successor_topic_trigger"]
    return settings


def _settings_event(settings: dict[str, Any] | None) -> dict[str, Any] | None:
    if settings is None:
        return None
    return approvals.json_value(
        {key: value for key, value in settings.items() if value is not None or key in _SETTING_KEYS}
    )


def _successor_topic(
    cur: psycopg.Cursor, change: dict[str, Any], actor: str, approval_source: dict[str, Any]
) -> UUID | None:
    """The open topic a proposal files its Memory under, unchanged since it was read.

    A proposal that describes a new topic opens it here, inside the applying transaction.
    """
    if change["successor_delivery"] != "topic":
        return None
    if change["successor_topic_id"] is None:
        existing = topics.get_topic(cur, change["successor_topic_name"])
        if existing is None:
            return topics.create_topic(
                cur,
                name=change["successor_topic_name"],
                trigger=change["successor_topic_trigger"],
                project_id=change["successor_project_id"],
                actor=actor,
                approval_source=approval_source,
            )["topic_id"]
        if (
            existing["archived_at"] is not None
            or existing["trigger"] != change["successor_topic_trigger"]
            or existing["project_id"] != change["successor_project_id"]
        ):
            raise MashuError(
                f"topic '{existing['name']}' was opened differently after this proposal was "
                "read; read it and update the proposal"
            )
        return topics.lock_open_topic(cur, existing["topic_id"])["topic_id"]
    topic = topics.lock_open_topic(cur, change["successor_topic_id"])
    if topic["project_id"] != change["successor_project_id"]:
        raise MashuError(
            f"topic '{topic['name']}' moved to another project after this proposal was read; "
            "read it and update the proposal"
        )
    return topic["topic_id"]


def _blank(text: Any) -> bool:
    return not isinstance(text, str) or not text.strip()


def _evidence_problems(evidence: Any) -> list[str]:
    if not isinstance(evidence, list) or not evidence:
        return [f"evidence needs at least one entry, each with {EVIDENCE_SHAPE}"]
    problems = []
    for index, row in enumerate(evidence):
        where = f"evidence[{index}]"
        if not isinstance(row, dict):
            problems.append(f"{where} must be an object with {EVIDENCE_SHAPE}")
            continue
        kind = row.get("kind")
        missing = []
        if kind in ("ledger", "trace"):
            if row.get("id") is None:
                missing.append("id")
            else:
                try:
                    UUID(str(row["id"]))
                except ValueError:
                    missing.append("an id that is a UUID")
        elif kind == "artifact":
            if _blank(row.get("ref")):
                missing.append("ref")
        else:
            missing.append("kind" if kind is None else f"a kind of {', '.join(EVIDENCE_KINDS)}")
            if row.get("id") is None and _blank(row.get("ref")):
                missing.append("id or ref")
        observation = row.get("observation")
        if _blank(observation):
            missing.append("observation")
        elif len(observation) > OBSERVATION_LIMIT:
            problems.append(
                f"{where}.observation is {len(observation)} characters; "
                f"the limit is {OBSERVATION_LIMIT}"
            )
        if missing:
            problem = f"{where} needs {EVIDENCE_SHAPE} (missing: {', '.join(missing)})"
            if "id or ref" in missing:
                problem += f"; {CONVERSATION_EVIDENCE}"
            problems.append(problem)
    return problems


def _shape_problems(
    operation: str, evidence: Any, fields: dict[str, Any], *, legacy_possible: bool
) -> list[str]:
    """Every problem with the request that can be seen without reading the database."""
    problems = []
    if operation not in OPERATIONS:
        problems.append(f"operation must be one of {', '.join(OPERATIONS)}")
        return problems + _evidence_problems(evidence)
    given = [name for name, value in fields.items() if value is not None]
    extra = [name for name in given if name not in _TAKES[operation]]
    if extra and operation == "redeliver":
        problems.append(
            f"redeliver only changes delivery settings and does not take {', '.join(extra)}; "
            "its evidence says why"
        )
    elif extra:
        problems.append(f"{operation} does not take {', '.join(extra)}")
    kind = fields["retirement_kind"]
    if operation in ("retire", "replace") and _blank(fields["retire_reason"]):
        problems.append(f"{operation} needs retire_reason")
    if operation == "retire":
        if kind == "superseded":
            problems.append("use replace to retire a memory as superseded")
        elif kind not in RETIREMENT_KINDS and not (kind == "legacy" and legacy_possible):
            problems.append(
                "retire takes retirement_kind withdrawn (the default) or relocated with its "
                "Temporary Context"
            )
        if kind == "relocated" and (
            fields["relocated_to_kind"] != "temporary_context" or fields["relocated_to_id"] is None
        ):
            problems.append(
                "relocated retirement needs relocated_to_kind='temporary_context' and "
                "relocated_to_id"
            )
        elif kind != "relocated" and (
            fields["relocated_to_kind"] is not None or fields["relocated_to_id"] is not None
        ):
            problems.append("a relocation destination is only valid for relocated retirement")
    if operation == "replace":
        if kind != "superseded":
            problems.append("replace takes retirement_kind 'superseded' or none")
        if fields["successor_nomination_id"] is None:
            problems.append("replace needs successor_nomination_id")
        if fields["successor_nomination_version"] is None:
            problems.append(
                "replace needs successor_nomination_version, the successor version just read"
            )
    if operation == "restore" and _blank(fields["restore_reason"]):
        problems.append("restore needs restore_reason")
    if operation == "redeliver" and fields["successor_settings"] is None:
        problems.append("redeliver needs successor_settings naming the new delivery")
    return problems + _evidence_problems(evidence)


def _gate_texts(
    evidence: list[dict[str, Any]], retire_reason: str | None, restore_reason: str | None
) -> None:
    texts = {"retire_reason": retire_reason, "restore_reason": restore_reason}
    for index, row in enumerate(evidence):
        texts[f"evidence[{index}].ref"] = row.get("ref")
        texts[f"evidence[{index}].observation"] = row.get("observation")
    redact.gate(texts)


def _validate_evidence(cur: psycopg.Cursor, evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The cited rows, which the shape pass already found well formed, as stored."""
    cleaned: list[dict[str, Any]] = []
    for row in evidence:
        kind = row["kind"]
        if kind in ("ledger", "trace"):
            reference = UUID(str(row["id"]))
            table, key = ("ledger", "ledger_id") if kind == "ledger" else ("trace", "trace_id")
            cur.execute(f"SELECT 1 FROM {table} WHERE {key} = %s", (reference,))
            if cur.fetchone() is None:
                raise MashuError(f"{kind} evidence {reference} does not exist")
            entry = {"kind": kind, "id": str(reference)}
        else:
            entry = {"kind": kind, "ref": row["ref"].strip()}
        entry["observation"] = row["observation"].strip()
        cleaned.append(entry)
    return cleaned


def _validate_change(
    cur: psycopg.Cursor,
    *,
    target: dict[str, Any],
    operation: str,
    retirement_kind: str | None,
    successor_nomination_id: UUID | None,
    relocated_to_id: UUID | None,
    allow_legacy: bool = False,
) -> dict[str, Any]:
    """The checks that read the database, run after the shape pass found nothing."""
    if operation == "redeliver":
        if target["status"] != "active":
            raise MashuError(
                f"memory {target['memory_id']} is {target['status']}; redeliver needs active memory"
            )
        return {}
    if operation in ("retire", "replace"):
        if target["status"] != "active":
            raise MashuError(
                f"memory {target['memory_id']} is {target['status']}; retire and replace "
                "need active memory"
            )
        if retirement_kind == "legacy" and not allow_legacy:
            raise MashuError(f"retirement_kind must be one of {', '.join(RETIREMENT_KINDS)}")
    if operation == "replace":
        cur.execute(
            "SELECT * FROM nomination WHERE nomination_id = %s FOR UPDATE",
            (successor_nomination_id,),
        )
        successor = cur.fetchone()
        if successor is None or successor["status"] != "pending":
            raise MashuError("replacement needs a pending successor nomination")
        return successor
    if operation == "retire" and retirement_kind == "relocated":
        cur.execute("SELECT 1 FROM temporary_context WHERE context_id = %s", (relocated_to_id,))
        if cur.fetchone() is None:
            raise MashuError(f"no temporary context {relocated_to_id}")
    if operation == "restore" and target["status"] != "retired":
        raise MashuError("restore needs a retired memory")
    return {}


def propose(
    cur: psycopg.Cursor,
    *,
    target_memory_id: UUID,
    target_revision_id: UUID,
    target_updated_at: datetime,
    operation: str,
    evidence: list[dict[str, Any]],
    actor: str,
    retirement_kind: str | None = None,
    retire_reason: str | None = None,
    successor_nomination_id: UUID | None = None,
    successor_nomination_version: int | None = None,
    successor_settings: dict[str, Any] | None = None,
    relocated_to_kind: str | None = None,
    relocated_to_id: UUID | None = None,
    restore_reason: str | None = None,
    change_id: UUID | None = None,
) -> dict[str, Any]:
    """Propose against the target and successor versions that were read.

    Every problem visible without the database is reported in one refusal before any row
    is read, so a caller can fix them all in one resend.
    """
    if operation == "replace" and retirement_kind is None:
        retirement_kind = "superseded"
    if operation == "retire" and retirement_kind is None:
        retirement_kind = "withdrawn"
    problems = _shape_problems(
        operation,
        evidence,
        {
            "retirement_kind": retirement_kind,
            "retire_reason": retire_reason,
            "successor_nomination_id": successor_nomination_id,
            "successor_nomination_version": successor_nomination_version,
            "successor_settings": successor_settings,
            "relocated_to_kind": relocated_to_kind,
            "relocated_to_id": relocated_to_id,
            "restore_reason": restore_reason,
        },
        legacy_possible=change_id is not None,
    )
    if problems:
        raise MalformedRequestError(problems)
    # A reference is a locator rather than a body, so its home directory is kept from ~
    # instead of being refused.
    evidence = [
        {**row, "ref": approvals.home_relative(row["ref"])} if row.get("ref") else row
        for row in evidence
    ]
    _gate_texts(evidence, retire_reason, restore_reason)
    current = None
    if change_id is not None:
        cur.execute("SELECT * FROM memory_change WHERE change_id = %s FOR UPDATE", (change_id,))
        current = cur.fetchone()
        if current is None or current["status"] != "pending":
            raise MashuError("only a pending memory change can be updated")
        if current["target_memory_id"] != target_memory_id:
            raise MashuError("updating a proposal cannot change its target Memory")
    target = _current(cur, target_memory_id)
    if target["revision_id"] != target_revision_id or target["updated_at"] != target_updated_at:
        raise ChangedSinceReadError(
            "target revision changed; read the current Memory before proposing"
        )
    successor = _validate_change(
        cur,
        target=target,
        operation=operation,
        retirement_kind=retirement_kind,
        successor_nomination_id=successor_nomination_id,
        relocated_to_id=relocated_to_id,
        allow_legacy=bool(current and current["retirement_kind"] == "legacy"),
    )
    if operation == "replace":
        if successor["version"] != successor_nomination_version:
            raise ChangedSinceReadError(
                "successor nomination version changed; read the current candidate before proposing"
            )
        successor_settings = _successor_settings(cur, target, successor_settings)
        successor_snapshot = _successor_snapshot(successor)
    elif operation == "redeliver":
        successor_settings = _successor_settings(cur, target, successor_settings)
        if successor_settings == stored_settings_of_memory(cur, target):
            raise MashuError("redeliver would leave the delivery settings as they are")
        successor_snapshot = None
    else:
        successor_snapshot = None
    basis = _validate_evidence(cur, evidence)
    conflicts = (
        _current_conflicts(cur, successor["content"], exclude_memory_id=target_memory_id)
        if operation == "replace"
        else _current_conflicts(cur, target["content"], exclude_memory_id=target_memory_id)
        if operation == "restore"
        else []
    )
    conflict_ids = [row["memory_id"] for row in conflicts]
    conflict_snapshot = _conflict_snapshot(conflicts)
    if operation == "replace" and (
        set(successor.get("conflicts") or []) != set(conflict_ids)
        or successor.get("conflict_snapshot") != conflict_snapshot
    ):
        raise ChangedSinceReadError(
            "successor nomination retirement conflicts changed; refresh and reread the candidate"
        )

    if change_id is None:
        cur.execute(
            """
            INSERT INTO memory_change
                (target_memory_id, target_revision_id, target_updated_at, operation,
                 retirement_kind, retire_reason, relocated_to_kind, relocated_to_id,
                 successor_nomination_id, successor_snapshot, successor_delivery,
                 successor_project_id, successor_topic_id, successor_topic_name,
                 successor_topic_trigger, restore_reason, evidence, conflict_ids,
                 conflict_snapshot, proposed_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s)
            RETURNING *
            """,
            (
                target_memory_id,
                target_revision_id,
                target["updated_at"],
                operation,
                retirement_kind,
                retire_reason,
                relocated_to_kind,
                relocated_to_id,
                successor_nomination_id,
                Jsonb(successor_snapshot) if successor_snapshot is not None else None,
                successor_settings["delivery"] if successor_settings else None,
                successor_settings["project_id"] if successor_settings else None,
                successor_settings["topic_id"] if successor_settings else None,
                successor_settings["topic_name"] if successor_settings else None,
                successor_settings["topic_trigger"] if successor_settings else None,
                restore_reason,
                Jsonb(basis),
                conflict_ids,
                Jsonb(conflict_snapshot),
                actor,
            ),
        )
    else:
        # proposed_by stays whoever made the proposal; an edit is recorded by its event's actor.
        cur.execute(
            """
            UPDATE memory_change
            SET target_revision_id = %s, target_updated_at = %s, operation = %s,
                retirement_kind = %s, retire_reason = %s, relocated_to_kind = %s,
                relocated_to_id = %s, successor_nomination_id = %s,
                successor_snapshot = %s, successor_delivery = %s, successor_project_id = %s,
                successor_topic_id = %s,
                successor_topic_name = %s, successor_topic_trigger = %s,
                restore_reason = %s, evidence = %s,
                conflict_ids = %s, conflict_snapshot = %s,
                proposed_at = now(), version = version + 1
            WHERE change_id = %s AND status = 'pending'
            RETURNING *
            """,
            (
                target_revision_id,
                target["updated_at"],
                operation,
                retirement_kind,
                retire_reason,
                relocated_to_kind,
                relocated_to_id,
                successor_nomination_id,
                Jsonb(successor_snapshot) if successor_snapshot is not None else None,
                successor_settings["delivery"] if successor_settings else None,
                successor_settings["project_id"] if successor_settings else None,
                successor_settings["topic_id"] if successor_settings else None,
                successor_settings["topic_name"] if successor_settings else None,
                successor_settings["topic_trigger"] if successor_settings else None,
                restore_reason,
                Jsonb(basis),
                conflict_ids,
                Jsonb(conflict_snapshot),
                change_id,
            ),
        )
    row = cur.fetchone()
    events.record(
        cur,
        "memory_change_proposed",
        actor,
        memory_id=target_memory_id,
        nomination_id=successor_nomination_id,
        detail={
            "change_id": str(row["change_id"]),
            "operation": operation,
            "target_revision_id": str(target_revision_id),
            "version": row["version"],
            "retirement_kind": retirement_kind,
            "retire_reason": retire_reason,
            "restore_reason": restore_reason,
            "successor_nomination_id": str(successor_nomination_id)
            if successor_nomination_id
            else None,
            "successor_snapshot": successor_snapshot,
            "successor_settings": _settings_event(successor_settings),
            "relocated_to_kind": relocated_to_kind,
            "relocated_to_id": str(relocated_to_id) if relocated_to_id else None,
            "conflict_ids": [str(item) for item in conflict_ids],
            "conflict_snapshot": conflict_snapshot,
            "evidence": basis,
        },
    )
    return _detail(cur, row)


def _delivery_label(delivery: str, topic_name: str | None) -> str:
    if delivery == "topic":
        return f"topic:{topic_name or '-'}"
    return delivery


def _project_name(cur: psycopg.Cursor, project_id: UUID | None) -> str:
    if project_id is None:
        return "every session"
    cur.execute("SELECT name FROM project WHERE project_id = %s", (project_id,))
    row = cur.fetchone()
    return row["name"] if row else str(project_id)


def _delivery_move(
    cur: psycopg.Cursor, row: dict[str, Any], target: dict[str, Any] | None
) -> list[str]:
    """What a proposal does to delivery, in the words both review screens print."""
    if row["successor_delivery"] is None:
        return []
    after = _delivery_label(row["successor_delivery"], row["successor_topic_name"])
    if row["successor_delivery"] == "project":
        after += f" ({_project_name(cur, row['successor_project_id'])})"
    lines = []
    if target is not None and row["operation"] == "redeliver":
        before = _delivery_label(target["delivery"], target.get("topic_name"))
        if target["delivery"] == "project":
            before += f" ({target.get('project_name') or '-'})"
        lines.append(f"delivery: {before} -> {after}")
    else:
        lines.append(f"replacement delivery: {after}")
    if row["successor_topic_trigger"] is not None:
        lines.append(
            f"opens topic {row['successor_topic_name']} for "
            f"{_project_name(cur, row['successor_project_id'])}: {row['successor_topic_trigger']}"
        )
    return lines


def _detail(cur: psycopg.Cursor, row: dict[str, Any]) -> dict[str, Any]:
    target = memories.memory_details(cur, row["target_memory_id"])
    row["target"] = target
    row["delivery_move"] = _delivery_move(cur, row, target)
    row["conflicts"] = nominations.conflict_rows(cur, row["conflict_ids"])
    row["destination"] = None
    if row["relocated_to_id"]:
        from mashu import temporary

        cur.execute(
            "SELECT t.content, t.expires_at, "
            + temporary.project_names_sql(cur)
            + " FROM temporary_context t LEFT JOIN project s ON s.project_id = t.project_id "
            "WHERE t.context_id = %s",
            (row["relocated_to_id"],),
        )
        row["destination"] = cur.fetchone()
    if row["successor_nomination_id"] is not None:
        cur.execute(
            "SELECT * FROM nomination WHERE nomination_id = %s", (row["successor_nomination_id"],)
        )
        row["successor"] = cur.fetchone()
        row["successor_changed"] = (
            _successor_snapshot(row["successor"]) != row["successor_snapshot"]
        )
    else:
        row["successor"] = None
    return row


def get(cur: psycopg.Cursor, change_id: UUID) -> dict[str, Any] | None:
    cur.execute("SELECT * FROM memory_change WHERE change_id = %s", (change_id,))
    row = cur.fetchone()
    return _detail(cur, row) if row else None


def pending(cur: psycopg.Cursor) -> list[dict[str, Any]]:
    cur.execute(
        "SELECT * FROM memory_change WHERE status = 'pending' ORDER BY proposed_at, change_id"
    )
    return [_detail(cur, row) for row in cur.fetchall()]


def _blocking_conflicts(rows: list[dict[str, Any]]) -> list[UUID]:
    return [row["memory_id"] for row in rows if row.get("retirement_kind") in BLOCKING_KINDS]


def _assert_conflicts_unchanged(
    cur: psycopg.Cursor, row: dict[str, Any], content: str
) -> list[dict[str, Any]]:
    current = _current_conflicts(cur, content, exclude_memory_id=row["target_memory_id"])
    current_ids = {item["memory_id"] for item in current}
    if current_ids != set(row["conflict_ids"] or []):
        raise ChangedSinceReadError(
            "retirement conflicts changed after this proposal was read; read the conflicts and "
            "update the proposal before applying it"
        )
    if _conflict_snapshot(current) != row["conflict_snapshot"]:
        raise ChangedSinceReadError(
            "retirement conflict details changed after this proposal was read; read the current "
            "reasons and update the proposal before applying it"
        )
    return current


def apply(
    cur: psycopg.Cursor,
    change_id: UUID,
    *,
    version: int,
    request_id: UUID,
    approval: dict[str, Any],
    actor: str,
    call: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Apply the exact displayed proposal once, atomically with its evidence and event.

    `call` is the one-call request a proposal was made for, keyed by the kind of call, stored
    with this request so its request_id cannot be replayed as another change.
    """
    cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (str(request_id),))
    cur.execute("SELECT * FROM memory_change WHERE apply_request_id = %s", (request_id,))
    reused = cur.fetchone()
    request = approvals.json_value(
        {"change_id": str(change_id), "version": version, "approval": approval}
    )
    request.update(call or {})
    if reused is not None:
        if reused["change_id"] != change_id or reused["apply_request"] != request:
            raise MashuError("request_id was already used for a different memory change request")
        return reused["applied_result"]

    cur.execute("SELECT * FROM memory_change WHERE change_id = %s FOR UPDATE", (change_id,))
    change = cur.fetchone()
    if change is None:
        raise MashuError(f"no memory change {change_id}")
    if change["status"] != "pending":
        raise MashuError(f"memory change is already {change['status']}")
    if change["version"] != version:
        raise ChangedSinceReadError(
            "memory change version changed; read the current proposal before applying"
        )
    cur.execute(
        "SELECT * FROM memory WHERE memory_id = %s FOR UPDATE", (change["target_memory_id"],)
    )
    target = cur.fetchone()
    if target is None:
        raise MashuError("target Memory no longer exists")
    fresh = _current(cur, target["memory_id"])
    if (
        fresh["revision_id"] != change["target_revision_id"]
        or fresh["updated_at"] != change["target_updated_at"]
    ):
        raise ChangedSinceReadError(
            "target Memory changed after this proposal was read; read it and update the proposal"
        )

    conflict_rows: list[dict[str, Any]] = []
    reversal_required = (
        change["operation"] == "restore" and target["retirement_kind"] in BLOCKING_KINDS
    )
    if change["operation"] == "replace":
        cur.execute(
            "SELECT * FROM nomination WHERE nomination_id = %s FOR UPDATE",
            (change["successor_nomination_id"],),
        )
        successor = cur.fetchone()
        if successor is None or successor["status"] != "pending":
            raise MashuError("replacement nomination is no longer pending")
        if _successor_snapshot(successor) != change["successor_snapshot"]:
            raise ChangedSinceReadError(
                "successor nomination changed after this proposal was read; read it and update "
                "the replacement proposal"
            )
        cur.execute(
            "SELECT pg_advisory_xact_lock(%s, %s)",
            (capacity.LOCK_NAMESPACE, capacity.LOCK_RETIREMENT),
        )
        conflict_rows = _assert_conflicts_unchanged(cur, change, successor["content"])
    elif change["operation"] == "restore":
        cur.execute(
            "SELECT pg_advisory_xact_lock(%s, %s)",
            (capacity.LOCK_NAMESPACE, capacity.LOCK_RETIREMENT),
        )
        conflict_rows = _assert_conflicts_unchanged(cur, change, target["content"])
        active = match.similar_active_memories(cur, target["content"])
        duplicates = [item for item in active if item["score"] >= config.match_threshold()]
        if duplicates:
            raise MashuError("a similar active Memory already exists; resolve that Memory first")

    gate: dict[str, Any] = {}
    approval_source = approvals.validate(
        approval,
        required_conflicts=_blocking_conflicts(conflict_rows),
        reversal_required=reversal_required,
        gate=gate,
    )

    result: dict[str, Any]
    if change["operation"] == "retire":
        retired = memories.retire(
            cur,
            target["memory_id"],
            reason=change["retire_reason"],
            retirement_kind=change["retirement_kind"],
            actor=actor,
            superseded_by=change["superseded_by"],
            relocated_to_kind=change["relocated_to_kind"],
            relocated_to_id=change["relocated_to_id"],
            approval_source=approval_source,
            _legacy_compat=change["retirement_kind"] == "legacy",
        )
        result = {"operation": "retire", "memory": retired}
    elif change["operation"] == "replace":
        admitted = nominations.admit(
            cur,
            change["successor_nomination_id"],
            actor=actor,
            delivery=change["successor_delivery"],
            expected_version=change["successor_snapshot"]["version"],
            project_id=change["successor_project_id"],
            project_override=True,
            topic_id=_successor_topic(cur, change, actor, approval_source),
            approval=approval_source,
            request_id=request_id,
            exclude_memory_id=target["memory_id"],
        )
        retired = memories.retire(
            cur,
            target["memory_id"],
            reason=change["retire_reason"],
            retirement_kind="superseded",
            actor=actor,
            superseded_by=UUID(str(admitted["memory_id"])),
            approval_source=approval_source,
        )
        result = {"operation": "replace", "memory": admitted, "retired": retired}
    elif change["operation"] == "redeliver":
        moved = memories.set_delivery(
            cur,
            target["memory_id"],
            actor=actor,
            delivery=change["successor_delivery"],
            project_id=change["successor_project_id"],
            clear_project=change["successor_project_id"] is None,
            topic_id=_successor_topic(cur, change, actor, approval_source),
            approval_source=approval_source,
        )
        result = {"operation": "redeliver", "memory": moved}
    else:
        restored = memories.restore(
            cur,
            target["memory_id"],
            reason=change["restore_reason"],
            actor=actor,
            approval_source=approval_source,
        )
        result = {"operation": "restore", "memory": restored}

    safe_result = {**approvals.json_value(result), **gate}
    cur.execute(
        """
        UPDATE memory_change
        SET status = 'applied', decided_by = %s, decided_at = now(), approval_source = %s,
            apply_request_id = %s, apply_request = %s, applied_result = %s,
            superseded_by = %s
        WHERE change_id = %s AND status = 'pending'
        RETURNING *
        """,
        (
            actor,
            Jsonb(approval_source),
            request_id,
            Jsonb(request),
            Jsonb(safe_result),
            UUID(str(result["memory"]["memory_id"])) if change["operation"] == "replace" else None,
            change_id,
        ),
    )
    if cur.rowcount != 1:
        raise MashuError("memory change was decided while being applied")
    events.record(
        cur,
        "memory_change_applied",
        actor,
        memory_id=target["memory_id"],
        nomination_id=change["successor_nomination_id"],
        detail={
            "change_id": str(change_id),
            "version": version,
            "operation": change["operation"],
            "approval_source": approval_source,
            "request_id": str(request_id),
            "result_memory_id": str(result["memory"]["memory_id"]),
            "successor_snapshot": change["successor_snapshot"]
            if change["operation"] == "replace"
            else None,
            "successor_settings": _settings_event(
                {
                    "delivery": change["successor_delivery"],
                    "project_id": change["successor_project_id"],
                    "topic_id": change["successor_topic_id"],
                    "topic_name": change["successor_topic_name"],
                    "topic_trigger": change["successor_topic_trigger"],
                }
            )
            if change["successor_delivery"] is not None
            else None,
        },
    )
    return safe_result


def redeliver_instructed(
    cur: psycopg.Cursor,
    memory_id: UUID,
    *,
    delivery: str,
    project_id: UUID | None,
    topic: str | None,
    topic_trigger: str | None,
    request_id: UUID,
    approval: dict[str, Any],
    actor: str,
) -> dict[str, Any]:
    """Propose and apply one instructed delivery move in a single transaction.

    The quoted instruction and its conversation reference become the proposal's evidence,
    so the change leaves the same proposal, application, and events as proposing and then
    applying it. Without `project_id`, always and project keep the Memory's project, an existing
    topic gives its own, and a new topic is listed in every session. A resent request_id
    answers with the first result.
    """
    request = approvals.json_value(
        {
            "memory_id": memory_id,
            "delivery": delivery,
            "project_id": project_id,
            "topic": topic,
            "topic_trigger": topic_trigger,
        }
    )
    cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (str(request_id),))
    cur.execute("SELECT * FROM memory_change WHERE apply_request_id = %s", (request_id,))
    reused = cur.fetchone()
    if reused is not None:
        stored = reused["apply_request"]
        if stored.get("redeliver") != request or stored["approval"] != approvals.json_value(
            approval
        ):
            raise MashuError("request_id was already used for a different memory change request")
        return {**reused["applied_result"], "change_id": reused["change_id"]}

    source = approvals.validate(approval)
    if "conversation_ref" not in source:
        raise MashuError("an instructed redeliver needs the conversation_ref of the instruction")
    target = _current(cur, memory_id)
    settings: dict[str, Any] = {"delivery": delivery, "project_id": project_id}
    if delivery == "topic":
        settings["topic"] = topic
        if topic_trigger is not None:
            settings["topic_trigger"] = topic_trigger
    else:
        if topic is not None or topic_trigger is not None:
            raise MashuError("topic and topic_trigger only apply to delivery 'topic'")
        if project_id is None:
            settings["project_id"] = target["project_id"]
    change = propose(
        cur,
        target_memory_id=memory_id,
        target_revision_id=target["revision_id"],
        target_updated_at=target["updated_at"],
        operation="redeliver",
        evidence=[
            {
                "kind": "artifact",
                "ref": source["conversation_ref"],
                "observation": f"the user instructed this delivery: {source['instruction']}",
            }
        ],
        successor_settings=settings,
        actor=actor,
    )
    result = apply(
        cur,
        change["change_id"],
        version=change["version"],
        request_id=request_id,
        approval=approval,
        actor=actor,
        call={"redeliver": request},
    )
    return {**result, "change_id": change["change_id"]}


#: What an instructed change takes beside its target and provenance. A relocation names a
#: Temporary Context only the user can register, so it stays on the proposal path.
_INSTRUCTED_TAKES = {
    "retire": {"retire_reason"},
    "replace": {"content", "why", "retire_reason"},
    "restore": {"restore_reason", "reversal_instruction"},
}
INSTRUCTED_OPERATIONS: tuple[str, ...] = tuple(_INSTRUCTED_TAKES)


def _instructed_problems(
    operation: str, approval: dict[str, Any], fields: dict[str, Any], *, content_limit: int
) -> list[str | OverLimit]:
    """Every problem with an instructed change that can be seen without reading any row."""
    problems: list[str | OverLimit] = []
    for key, needs in (
        ("instruction", "a short exact quote of the user's words"),
        ("conversation_ref", "a reference to the conversation the instruction came from"),
    ):
        text = approval.get(key)
        if _blank(text):
            problems.append(f"{key} needs {needs}")
        elif len(text.strip()) > approvals.TEXT_LIMIT:
            problems.append(OverLimit(key, approvals.TEXT_LIMIT, len(text.strip())))
    if operation not in _INSTRUCTED_TAKES:
        problems.append(
            f"operation must be one of {', '.join(INSTRUCTED_OPERATIONS)}; a delivery move "
            "takes memory_redeliver"
        )
        return problems
    given = {**fields, "reversal_instruction": approval.get("reversal_instruction")}
    extra = [
        name
        for name, value in given.items()
        if value is not None and name not in _INSTRUCTED_TAKES[operation]
    ]
    if extra:
        problems.append(f"{operation} does not take {', '.join(extra)}")
    if operation == "retire":
        if _blank(fields["retire_reason"]):
            problems.append("retire needs retire_reason")
    elif operation == "replace":
        if _blank(fields["content"]):
            problems.append("replace needs content, the successor rule")
        else:
            problems += memories.body_problems(
                fields["content"], limit=content_limit, why=fields["why"]
            )
    elif _blank(fields["restore_reason"]):
        problems.append("restore needs restore_reason")
    return problems


def _require_acknowledged(
    cur: psycopg.Cursor, approval: dict[str, Any], conflict_ids: list[UUID], subject: str
) -> None:
    """Stop before writing when the withdrawn or legacy conflicts go unaddressed.

    Nothing of the call survives the refusal, so it carries the conflicts for the agent to
    show the user instead of pointing at rows it could read.
    """
    rows = nominations.conflict_rows(cur, conflict_ids)
    blocking = nominations.blocking_conflicts(rows)
    if approvals.acknowledges_conflicts(approval, blocking):
        return
    if blocking:
        reason = (
            f"{subject} repeats Memory retired as withdrawn or legacy, so nothing was written. "
            "Show the user `conflicts`; if they address them, resend with their memory_id "
            "values as conflict_ids and the user's words as conflict_instruction"
        )
    else:
        reason = "conflict_ids name no current withdrawn or legacy conflict; resend without them"
    shown = [row for row in rows if row["memory_id"] in blocking]
    raise RetiredConflictError(reason, _conflict_snapshot(shown))


def change_instructed(
    cur: psycopg.Cursor,
    memory_id: UUID,
    *,
    operation: str,
    request_id: UUID,
    approval: dict[str, Any],
    actor: str,
    retire_reason: str | None = None,
    content: str | None = None,
    why: str | None = None,
    restore_reason: str | None = None,
    queue_replace: bool = False,
) -> dict[str, Any]:
    """Propose and apply one instructed retire, replace, or restore in a single transaction.

    With `queue_replace` a replace is only proposed: the user applies it in review.

    The target is read here, a replacement's successor is nominated here, and the quoted
    instruction with its conversation reference becomes the evidence, so the change leaves
    the same rows and events as nominating, proposing, and applying it. A resent request_id
    answers with the first result.
    """
    fields = {
        "retire_reason": retire_reason,
        "content": content,
        "why": why,
        "restore_reason": restore_reason,
    }
    problems = _instructed_problems(
        operation, approval, fields, content_limit=settings.limit(cur, "content_limit")
    )
    if problems:
        raise MalformedRequestError(problems)
    redact.gate(
        {
            "instruction": approval["instruction"],
            "conversation_ref": approval["conversation_ref"],
            "conflict_instruction": approval.get("conflict_instruction"),
            "reversal_instruction": approval.get("reversal_instruction"),
            **fields,
        }
    )
    request = approvals.json_value({"memory_id": memory_id, "operation": operation, **fields})
    cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (str(request_id),))
    cur.execute("SELECT * FROM memory_change WHERE apply_request_id = %s", (request_id,))
    reused = cur.fetchone()
    if reused is not None:
        stored = reused["apply_request"]
        if stored.get("instructed") != request or stored["approval"] != approvals.json_value(
            approval
        ):
            raise MashuError("request_id was already used for a different memory change request")
        return {**reused["applied_result"], "change_id": reused["change_id"]}

    instruction = approval["instruction"].strip()
    target = _current(cur, memory_id)
    proposal: dict[str, Any] = {}
    if operation == "retire":
        proposal = {"retirement_kind": "withdrawn", "retire_reason": retire_reason}
    elif operation == "replace":
        if queue_replace:
            # A queued replace has no applied request to replay, so a resend finds the
            # proposal it left by its target and successor body instead of filing another.
            cur.execute(
                """
                SELECT c.change_id FROM memory_change c
                JOIN nomination n ON n.nomination_id = c.successor_nomination_id
                WHERE c.target_memory_id = %s AND c.operation = 'replace'
                  AND c.status = 'pending' AND n.content = %s
                """,
                (memory_id, content),
            )
            waiting = cur.fetchone()
            if waiting is not None:
                return _queued_replace(waiting["change_id"])
        successor = nominations.nominate_user_explicit(
            cur,
            content=content,
            actor=actor,
            project_id=target["project_id"],
            why=why,
            join_pending=False,
        )["nomination"]
        _require_acknowledged(cur, approval, successor["conflicts"] or [], "the new content")
        proposal = {
            "retire_reason": retire_reason or f"replaced on the user's instruction: {instruction}",
            "successor_nomination_id": successor["nomination_id"],
            "successor_nomination_version": successor["version"],
        }
    else:
        if target["status"] == "retired":
            conflicts = _current_conflicts(cur, target["content"], exclude_memory_id=memory_id)
            _require_acknowledged(
                cur, approval, [row["memory_id"] for row in conflicts], "the restored Memory"
            )
        if target["retirement_kind"] in BLOCKING_KINDS and _blank(
            approval.get("reversal_instruction")
        ):
            raise MashuError(
                f"memory {memory_id} was retired as {target['retirement_kind']} "
                f"({target['retire_reason']}); restoring it also needs reversal_instruction, "
                "the user's words addressing that retirement"
            )
        proposal = {"restore_reason": restore_reason}
    change = propose(
        cur,
        target_memory_id=memory_id,
        target_revision_id=target["revision_id"],
        target_updated_at=target["updated_at"],
        operation=operation,
        evidence=[
            {
                "kind": "artifact",
                "ref": approval["conversation_ref"].strip(),
                "observation": f"the user instructed this {operation}: {instruction}",
            }
        ],
        actor=actor,
        **proposal,
    )
    if operation == "replace" and queue_replace:
        return _queued_replace(change["change_id"])
    result = apply(
        cur,
        change["change_id"],
        version=change["version"],
        request_id=request_id,
        approval=approval,
        actor=actor,
        call={"instructed": request},
    )
    return {**result, "change_id": change["change_id"]}


def _queued_replace(change_id: UUID) -> dict[str, Any]:
    return {"applied": False, "queued": True, "change_id": change_id, "note": QUEUED_REPLACE}


#: What an agent is told after a replace was left for review, so it does not report it done.
QUEUED_REPLACE = (
    "not applied: agent approval is off in Mashu's settings, so the replace waits in the "
    "user's review queue and the old rule stays in force until they apply it. Tell the user "
    "it waits for their review; do not say it was replaced."
)


def decide(
    cur: psycopg.Cursor,
    change_id: UUID,
    *,
    status: str,
    actor: str,
    reason: str | None = None,
    by_agent: bool = False,
) -> dict[str, Any]:
    """Decline or withdraw a proposal, retaining why it left the queue.

    A replace takes its successor nomination out of the queue with it. With `by_agent` a
    proposal whose successor is a user instruction is refused: only the user's review ends it.
    """
    if status not in ("declined", "withdrawn"):
        raise MashuError("a memory change can be declined or withdrawn")
    if not reason or not reason.strip():
        raise MashuError(f"{status} needs a reason")
    redact.gate({"reason": reason})
    cur.execute("SELECT * FROM memory_change WHERE change_id = %s FOR UPDATE", (change_id,))
    row = cur.fetchone()
    if row is None or row["status"] != "pending":
        raise MashuError("memory change is no longer pending")
    successor = None
    if row["successor_nomination_id"] is not None:
        cur.execute(
            "SELECT * FROM nomination WHERE nomination_id = %s FOR UPDATE",
            (row["successor_nomination_id"],),
        )
        successor = cur.fetchone()
    # memory_change_instructed files the user's words as a user_explicit successor, and that
    # is the mark it leaves on a replace it queues for review.
    if by_agent and successor is not None and successor["kind"] == "user_explicit":
        raise MashuError(
            "this replace carries the user's instruction and waits for their review; only the "
            "user can decline or withdraw it"
        )
    cur.execute(
        "UPDATE memory_change SET status = %s, decided_by = %s, decided_at = now(), "
        "decision_reason = %s "
        "WHERE change_id = %s RETURNING *",
        (status, actor, reason, change_id),
    )
    result = cur.fetchone()
    events.record(
        cur,
        f"memory_change_{status}",
        actor,
        memory_id=row["target_memory_id"],
        nomination_id=row["successor_nomination_id"],
        detail={"change_id": str(change_id), "version": row["version"], "reason": reason},
    )
    if successor is not None and successor["status"] == "pending":
        cur.execute(
            "SELECT 1 FROM memory_change WHERE successor_nomination_id = %s AND status = 'pending'",
            (successor["nomination_id"],),
        )
        if cur.fetchone() is None:
            nominations.decline(
                cur,
                successor["nomination_id"],
                actor=actor,
                reason=f"its replace proposal was {status}: {reason}",
            )
    return result
