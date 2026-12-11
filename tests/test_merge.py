"""Merging one machine's store into a shared one, as `mashu admin merge-from` does."""

from __future__ import annotations

import asyncio
from uuid import uuid4

import psycopg
import pytest
from psycopg.rows import dict_row

from conftest import ADMIN_DSN, TEST_DB, emptied, fresh_database
from mashu import cli, nominations, server, topics
from mashu.migrate import migrate


@pytest.fixture(scope="session")
def second_database() -> str:
    dsn = fresh_database(f"{TEST_DB}_second")
    migrate(dsn)
    yield dsn
    with psycopg.connect(ADMIN_DSN, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{TEST_DB}_second" WITH (FORCE)')


def tools(dsn: str, monkeypatch: pytest.MonkeyPatch):
    pytest.importorskip("mcp.server")
    monkeypatch.setenv("MASHU_DATABASE_URL", dsn)
    built = server.build_server()
    return lambda tool, **arguments: (
        asyncio.run(built.call_tool(tool, arguments)).structured_content
    )


def admit_filed(dsn: str, filed: dict, *, delivery: str, topic: str | None = None) -> dict:
    """Admit a candidate an agent filed, as the user does in review."""
    assert filed["ok"] is True, filed
    nomination = filed["nomination"]
    with psycopg.connect(dsn, row_factory=dict_row) as conn, conn.cursor() as cur:
        topic_id = topics.get_topic(cur, topic)["topic_id"] if topic else None
        memory = nominations.admit(
            cur,
            nomination["nomination_id"],
            actor="user",
            delivery=delivery,
            expected_version=nomination["version"],
            topic_id=topic_id,
            approval={"kind": "user_direct"},
            request_id=uuid4(),
        )
    return {"ok": True, "memory": {"memory_id": str(memory["memory_id"])}}


def fill(dsn: str, monkeypatch: pytest.MonkeyPatch, tag: str, folder: str) -> dict:
    """A store as a machine's sessions leave it: projects, rules, evidence, a task and rulings."""
    assert cli.main(["--dsn", dsn, "project", "--add", "shared", "--folder", folder]) == 0
    assert cli.main(["--dsn", dsn, "project", "--add", f"only-{tag}"]) == 0
    assert (
        cli.main(["--dsn", dsn, "topic", "--add", "deploys", "--trigger", "Before deploying"]) == 0
    )
    call = tools(dsn, monkeypatch)
    admitted = admit_filed(
        dsn,
        call(
            "memory_admit",
            instruction=f"Remember the {tag} rule",
            content=f"Always check the {tag} runbook before restarting anything",
        ),
        delivery="always",
    )
    on_topic = admit_filed(
        dsn,
        call(
            "memory_admit",
            instruction=f"Remember the {tag} deploy rule",
            content=f"Deploy {tag} only after the smoke test passes",
        ),
        delivery="topic",
        topic="deploys",
    )
    # A change names the revision it acts on by (memory_id, revision_id), not by a primary key.
    retired = call(
        "memory_change_instructed",
        memory_id=on_topic["memory"]["memory_id"],
        operation="retire",
        instruction=f"Retire the {tag} deploy rule",
        conversation_ref="conversation:test",
        request_id=str(uuid4()),
        retire_reason="the pipeline checks it now",
    )
    assert retired["ok"] is True, retired
    pained = call(
        "pain_report",
        what=f"{tag} restarted the wrong service",
        prevention=f"Name the {tag} service before restarting it",
        project="shared",
    )
    assert pained["ok"] is True, pained
    made = call("task_create", project="shared", name=f"{tag} migration", goal="move it")
    task_id = made["task"]["task_id"]
    written = call(
        "task_checkpoint",
        task_id=task_id,
        expect_updated_at=made["state"]["updated_at"],
        status_text="half done",
        rulings=[{"ruling": f"{tag} keeps its port", "user_instruction": "ポートはそのまま"}],
    )
    assert written["ok"] is True, written
    return {"memories": [admitted, on_topic], "task_id": task_id}


def rows(dsn: str, query: str, *params) -> list[dict]:
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        return conn.execute(query, params).fetchall()


def test_a_machine_store_merges_once_with_its_history_and_shared_names(
    dsn, second_database, monkeypatch, capsys
):
    target, source = dsn, emptied(second_database)
    fill(target, monkeypatch, "mac", "/Users/someone/work/shared")
    fill(source, monkeypatch, "win", "C:/Users/someone/shared")
    before = {
        table: rows(target, f"SELECT count(*) AS n FROM {table}")[0]["n"]
        for table in ("memory", "memory_change", "ledger", "task", "ruling", "route", "event_log")
    }
    added = {table: rows(source, f"SELECT count(*) AS n FROM {table}")[0]["n"] for table in before}

    assert cli.main(["--dsn", target, "admin", "merge-from", source]) == 0
    out = capsys.readouterr().out
    assert "projects joined by name: shared" in out and "topics joined by name: deploys" in out
    assert rows(target, "SELECT count(*) AS n FROM memory")[0]["n"] == before["memory"]

    assert cli.main(["--dsn", target, "admin", "merge-from", source, "--apply"]) == 0
    capsys.readouterr()
    for table, count in before.items():
        assert rows(target, f"SELECT count(*) AS n FROM {table}")[0]["n"] == count + added[table]

    # One project and one topic per name; the other machine's folder now leads to it.
    assert [row["name"] for row in rows(target, "SELECT name FROM project ORDER BY name")] == [
        "only-mac",
        "only-win",
        "shared",
    ]
    assert rows(target, "SELECT count(*) AS n FROM topic WHERE name = 'deploys'")[0]["n"] == 1
    # Each machine's folder (stored as that platform writes paths) leads to the one project.
    routed = rows(
        target,
        "SELECT p.name, count(*) AS n FROM route r JOIN project p USING (project_id) "
        "GROUP BY p.name",
    )
    assert routed == [{"name": "shared", "n": 2}]
    task = rows(
        target,
        "SELECT p.name FROM task t JOIN project p USING (project_id) WHERE t.name = %s",
        "win migration",
    )
    assert task == [{"name": "shared"}]

    # The merged store serves the other machine's rules to a session in the shared project.
    monkeypatch.setenv("MASHU_DATABASE_URL", target)
    call = tools(target, monkeypatch)
    booted = call("session_bootstrap", project="shared")
    always = " ".join(rule["content"] for rule in booted["always"])
    assert "win runbook" in always and "mac runbook" in always

    # A second run copies nothing, events included (the bootstrap above logged its own).
    settled = {
        table: rows(target, f"SELECT count(*) AS n FROM {table}")[0]["n"] for table in before
    }
    assert cli.main(["--dsn", target, "admin", "merge-from", source, "--apply"]) == 0
    assert "copied 0 rows" in capsys.readouterr().out
    for table, count in settled.items():
        assert rows(target, f"SELECT count(*) AS n FROM {table}")[0]["n"] == count


def test_stores_at_different_schema_versions_are_not_merged(dsn, old_store, capsys):
    source = old_store("0027")
    assert cli.main(["--dsn", dsn, "admin", "merge-from", source, "--apply"]) == 1
    assert "different schema versions" in capsys.readouterr().err
