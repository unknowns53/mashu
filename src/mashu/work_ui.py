"""Human-facing browser for tasks and projects."""

from __future__ import annotations

import datetime as dt
import os
from typing import Any
from uuid import UUID

from mashu import application, close_ui, db, projects, screen, task_actions, tasks
from mashu.errors import DuplicateTaskError, MashuError
from mashu.memory_ui import Order, _next_order, _order_text, _ordered

ACTOR = "user"
VIEWS = ("active", "dormant", "closed", "projects")
_VIEW_KEYS = {str(number): view for number, view in enumerate(VIEWS, 1)}

_TASK_KEYS = (
    "  ↑↓/jk move   Home/End   PgUp/PgDn   / search   ⏎ details   ? help\n"
    "  n new   e edit   t renew   c close   o reopen   s sort   v reverse   ← back   q quit"
)
_PROJECT_KEYS = (
    "  ↑↓/jk move   Home/End   PgUp/PgDn   / search   ⏎ details   ? help\n"
    "  n new project   e edit   s sort   v reverse   ← back   q quit"
)
_DETAIL_KEYS = "  space read on   q quit   ? help   any other key goes back"

_HELP = """
  1 / 2 / 3 / 4  show active, dormant, or closed tasks, or projects
  ↑↓ or j/k      move one row
  Home/End       go to the first or last row
  PgUp/PgDn      move one screenful
  /              search tasks by id, name, project, state, proposal, or history,
                 and projects by id, name, or folder
  ⏎              read the selected task or project in full
  space          while reading, show the next screenful
  n              create a task; in the projects view, create a project
  e              edit the selected task or project
  t              renew the selected active or dormant task, making it active
  c              close the selected active or dormant task
  o              reopen the selected closed task
  s              sort by the next key: updated, created, project, then back to the
                 listed order (created, then name for projects)
  v              reverse the order
  ← or Esc       clear the search; without a search, go back
  ?              show this help
  q              quit Mashu
"""
_HELP_KEYS = "  space read on   q quit   any other key goes back"


def _short(value: Any) -> str:
    return str(value)[:8]


def _date(value: Any) -> str:
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    return str(value) if value else "-"


def _task_id(row: dict[str, Any]) -> UUID:
    return row["task"]["task_id"]


def _row_id(view: str, row: dict[str, Any]) -> UUID:
    return row["project_id"] if view == "projects" else _task_id(row)


def _find(rows: list[dict[str, Any]], wanted: UUID | None, view: str) -> int | None:
    if wanted is None:
        return None
    return next((at for at, row in enumerate(rows) if _row_id(view, row) == wanted), None)


def _load_tasks(dsn: str | None, activity: str) -> list[dict[str, Any]]:
    """Load one task view and the history a person may inspect or search."""
    with db.transaction(dsn) as cur:
        return task_actions.task_view(cur, activity)


def _load_projects(dsn: str | None) -> list[dict[str, Any]]:
    with db.transaction(dsn) as cur:
        return projects.list_projects(cur)


def _load(dsn: str | None, view: str) -> list[dict[str, Any]]:
    return _load_projects(dsn) if view == "projects" else _load_tasks(dsn, view)


def _flatten(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, dict):
        return [text for item in value.values() for text in _flatten(item)]
    if isinstance(value, (list, tuple)):
        return [text for item in value for text in _flatten(item)]
    return [str(value)]


def _matches_task(row: dict[str, Any], query: str) -> bool:
    """Match identity, state, proposal, and readable history fields."""
    task = row["task"]
    state = row["state"]
    proposal = row.get("proposal") or {}
    values: list[Any] = [
        task.get("task_id"),
        task.get("name"),
        task.get("project_name"),
        row.get("activity"),
        state,
        proposal.get("outcome"),
        proposal.get("reason"),
    ]
    for history in (
        "rulings",
        "settled_rulings",
        "superseded_rulings",
        "withdrawn_rulings",
        "attempts",
        "decisions",
        "checkpoints",
        "artifacts",
    ):
        values.extend(row.get(history) or [])
    needle = query.casefold()
    return any(needle in text.casefold() for value in values for text in _flatten(value))


def _matches_project(row: dict[str, Any], query: str) -> bool:
    needle = query.casefold()
    values = (row.get("project_id"), row.get("name"), *row.get("folders", ()))
    return any(needle in str(value).casefold() for value in values if value is not None)


def _filtered(rows: list[dict[str, Any]], view: str, query: str) -> list[dict[str, Any]]:
    match = _matches_project if view == "projects" else _matches_task
    return [row for row in rows if not query or match(row, query)]


def _tabs(view: str) -> str:
    tabs = []
    for number, name in enumerate(VIEWS, 1):
        label = f"{number} {name}"
        tabs.append(screen.bold(f"[{label}]") if name == view else label)
    return "  " + "   ".join(tabs)


def _sorts(view: str) -> tuple[str, ...]:
    return application.PROJECT_SORTS if view == "projects" else application.TASK_SORTS


def _heading(view: str, shown: int, total: int, query: str, order: Order = None) -> str:
    noun = "project" if view == "projects" else "task"
    count = f"{shown}/{total}" if query else str(total)
    suffix = f"  ·  search {screen.accent(repr(query))}" if query else ""
    suffix += _order_text(order)
    title = screen.bold(screen.accent("Work"))
    return f"{title}\n{_tabs(view)}\n  {count} {view} {noun}(s){suffix}"


def _help() -> None:
    offset = 0
    body = _HELP.strip("\n")
    while True:
        title = screen.bold(screen.accent("Work help"))
        page, more = screen.paged(f"{title}\n\n\n{body}", offset, _HELP_KEYS)
        screen.paint(page + "\n" + _HELP_KEYS)
        key = screen.getkey()
        if key == "q":
            raise screen.Quit()
        if key != "space" or not more:
            return
        offset = more


def _task_line(row: dict[str, Any], width: int) -> str:
    task = row["task"]
    proposal = row.get("proposal")
    marker = screen.warning("◌") if proposal and proposal["stale"] else "●" if proposal else " "
    project = screen.pad(task["project_name"], 12)
    fixed = f" {marker} {_short(task['task_id'])}  {project}  "
    label = task["name"]
    if row["activity"] == "closed":
        label += f"  [{task['outcome']}]"
    return fixed + screen.clip(label, max(1, width - screen.cells(fixed)))


def _project_line(row: dict[str, Any], width: int) -> str:
    counts = f"{row['n_tasks_active']:>2}a {row['n_tasks_dormant']:>2}d {row['n_tasks_closed']:>2}c"
    fixed = f"   {_short(row['project_id'])}  {counts}  "
    return fixed + screen.clip(row["name"], max(1, width - screen.cells(fixed)))


def _field(label: str, value: Any, indent: str = "  ", width: int = 0) -> list[str]:
    """A labelled value whose wrapped rows continue under the value, not the label."""
    if value in (None, "", []):
        return []
    if isinstance(value, (list, tuple)):
        lines = [f"{indent}{screen.bold(label)}"]
        for item in value:
            lines.extend(screen.wrap(f"• {item}", indent + "  ").splitlines())
        return lines
    name = label.ljust(width)
    hang = " " * (len(indent) + len(name) + 2)
    wrapped = screen.wrap(str(value), hang).splitlines()
    if not wrapped:
        return []
    return [f"{indent}{screen.bold(name)}  {wrapped[0][len(hang) :]}", *wrapped[1:]]


#: Where the fields of one history entry start, one level under the entry's own line.
_ENTRY = "      "


def _history_lines(row: dict[str, Any]) -> list[str]:
    """All immutable history, in the same groups as `mashu task show`."""
    lines: list[str] = []
    rulings = row.get("rulings") or []
    settled = row.get("settled_rulings") or []
    superseded = row.get("superseded_rulings") or []
    withdrawn = row.get("withdrawn_rulings") or []
    if rulings or settled or superseded or withdrawn:
        lines.append(screen.accent(f"  User decisions ({len(rulings)})"))
        for item in rulings:
            dated = f"{_short(item['ruling_id'])}  {_date(item.get('on'))}"
            lines.append(f"    {screen.dim(dated)}")
            lines.extend(_field("decision", item.get("ruling"), _ENTRY, 9))
            lines.extend(_field("quote", item.get("user_said"), _ENTRY, 9))
        for item in settled:
            dated = f"{_short(item['ruling_id'])}  {_date(item.get('created_at'))}  settled"
            lines.append(f"    {screen.dim(dated)}")
            lines.extend(_field("decision", item.get("ruling"), _ENTRY, 9))
            lines.extend(_field("quote", item.get("user_instruction"), _ENTRY, 9))
            where = item.get("settled_in") or "-"
            if item.get("settled_note"):
                where = f"{where} ({item['settled_note']})"
            lines.extend(_field("settled", where, _ENTRY, 9))
        for item in superseded:
            dated = f"{_short(item['ruling_id'])}  {_date(item.get('created_at'))}  superseded"
            lines.append(f"    {screen.dim(dated)}")
            lines.extend(_field("decision", item.get("ruling"), _ENTRY, 9))
            lines.extend(_field("quote", item.get("user_instruction"), _ENTRY, 9))
            lines.extend(_field("by", _short(item.get("superseded_by")), _ENTRY, 9))
        for item in withdrawn:
            dated = f"{_short(item['ruling_id'])}  {_date(item.get('created_at'))}  withdrawn"
            lines.append(f"    {screen.dim(dated)}")
            lines.extend(_field("decision", item.get("ruling"), _ENTRY, 9))
            lines.extend(_field("quote", item.get("user_instruction"), _ENTRY, 9))
            lines.extend(_field("withdrawn", item.get("withdrawn_because"), _ENTRY, 9))
    artifacts = row.get("artifacts") or []
    artifacts_by_id = {item["reference_id"]: item for item in artifacts}
    if artifacts:
        lines.append(screen.accent(f"  Artifacts ({len(artifacts)})"))
        for item in artifacts:
            label = f"  ({item['label']})" if item.get("label") else ""
            lines.append(
                f"    {_short(item['reference_id'])}  {_date(item.get('created_at'))}  "
                f"{item.get('kind', 'other')}"
            )
            lines.extend(_field("locator", f"{item.get('locator') or '-'}{label}", _ENTRY))

    checkpoints = row.get("checkpoints") or []
    if checkpoints:
        lines.append(screen.accent(f"  Checkpoints ({len(checkpoints)})"))
        for item in checkpoints:
            dated = f"{_date(item.get('created_at'))}  {item.get('created_by', '-')}"
            lines.append(f"    {screen.dim(dated)}")
            lines.extend(_field("changed", item.get("what_changed"), _ENTRY, 8))
            for reference_id in item.get("evidence") or []:
                artifact = artifacts_by_id.get(reference_id)
                evidence = (
                    f"{artifact['kind']}  {artifact['locator']}"
                    if artifact
                    else _short(reference_id)
                )
                lines.extend(_field("evidence", evidence, _ENTRY, 8))

    attempts = row.get("attempts") or []
    if attempts:
        lines.append(screen.accent(f"  Agent attempts, old record ({len(attempts)})"))
        for item in attempts:
            dated = f"{_date(item.get('created_at'))}  {item.get('created_by', '-')}"
            lines.append(f"    {screen.dim(dated)}")
            lines.extend(_field("attempt", item.get("attempt"), _ENTRY, 7))
            for field in ("result", "reason", "next"):
                lines.extend(_field(field, item.get(field), _ENTRY, 7))

    decisions = row.get("decisions") or []
    if decisions:
        lines.append(screen.accent(f"  Agent decisions, old record ({len(decisions)})"))
        for item in decisions:
            dated = f"{_date(item.get('created_at'))}  {item.get('created_by', '-')}"
            lines.append(f"    {screen.dim(dated)}")
            lines.extend(_field("decision", item.get("decision"), _ENTRY, 10))
            lines.extend(_field("reason", item.get("reason"), _ENTRY, 10))
            if item.get("supersedes_ids"):
                superseded = ", ".join(_short(ident) for ident in item["supersedes_ids"])
                lines.extend(_field("supersedes", superseded, _ENTRY, 10))
    return lines


def _task_detail(row: dict[str, Any]) -> str:
    task, state = row["task"], row["state"]
    lines = [
        screen.bold(f"  {_short(task['task_id'])}  {task['name']}"),
        f"  {task['project_name']}  ·  {row['heading']}",
        f"  status  {task['status']} / {row['activity']}",
        f"  size  card {tasks.card_cost(task['name'], state)}/{row['card_limit']}"
        f"  ·  detail {tasks.state_cost(task['name'], state)}/{row['detail_limit']}",
    ]
    if task["status"] == "closed":
        lines.extend(_field("outcome", task.get("outcome")))
        lines.extend(_field("close reason", task.get("close_reason")))
    proposal = row.get("proposal")
    if proposal:
        stale = "  STALE" if proposal["stale"] else ""
        lines.append(
            screen.warning(
                f"  Proposal  {proposal['outcome']} by {proposal['proposed_by']} "
                f"on {proposal['on_date']}{stale}"
            )
        )
        lines.extend(_field("proposal reason", proposal["reason"]))
    lines.append("")
    for label, key in (
        ("Goal", "goal"),
        ("Approach", "approach"),
        ("Status", "status_text"),
        *((("Phase", "phase"),) if task["status"] != "closed" else ()),
        ("Open questions", "open_questions"),
        ("Blockers", "blockers"),
        ("Next actions", "next_actions"),
    ):
        lines.extend(_field(label, state.get(key)))
    if all(not state.get(key) for key in tasks.EDITABLE_FIELDS):
        lines.append(screen.dim("  (no current state written)"))
    history = _history_lines(row)
    if history:
        lines.extend(("", screen.bold("  History"), *history))
    return "\n".join(lines)


def _project_detail(row: dict[str, Any]) -> str:
    lines = [
        screen.bold(f"  {_short(row['project_id'])}  {row['name']}"),
        f"  tasks  {row['n_tasks_active']} active  ·  {row['n_tasks_dormant']} dormant  "
        f"·  {row['n_tasks_closed']} closed",
        *(f"  folder  {folder}" for folder in row.get("folders", ())),
        f"  created  {_date(row.get('created_at'))}",
    ]
    return "\n".join(lines)


def _detail(row: dict[str, Any], view: str) -> str:
    return _project_detail(row) if view == "projects" else _task_detail(row)


def _screen_text(
    rows: list[dict[str, Any]],
    at: int,
    view: str,
    note: str = "",
    *,
    total: int,
    query: str,
    order: Order = None,
) -> str:
    head = _heading(view, len(rows), total, query, order)
    width = screen.terminal_width() - 1
    line = _project_line if view == "projects" else _task_line
    listed = [line(row, width) for row in rows]
    if rows:
        listed[at] = screen.selected(listed[at])
    else:
        listed = [screen.dim("  no matches; / searches again, ← clears the search")]
    preview = _detail(rows[at], view) if rows else ""
    return screen.list_with_preview(head, listed, at, preview, _keys(view), note)


def _search(current: str) -> str | None:
    prompt = f"  search [{current}; empty clears]: " if current else "  search [empty clears]: "
    try:
        return input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return None


def _readline(prompt: str) -> str | None:
    try:
        return input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return None


def _confirm(question: str) -> bool:
    answer = _readline(f"  {question} [y/N]: ")
    return bool(answer and answer.casefold().startswith("y"))


def _show_detail(row: dict[str, Any], view: str) -> None:
    body, offset = _detail(row, view), 0
    while True:
        under = f"\n{_DETAIL_KEYS}"
        page, more = screen.paged(body, offset, under)
        screen.paint(page + "\n" + under)
        key = screen.getkey()
        if key == "q":
            raise screen.Quit()
        if key == "?":
            _help()
            continue
        if key != "space" or not more:
            return
        offset = more


def _duplicate_candidates(error: DuplicateTaskError) -> str:
    lines = ["  Similar open tasks:"]
    for row in error.candidates:
        task = row["task"]
        lines.append(f"    {_short(task['task_id'])}  {task['name']}  [{row['activity']}]")
    return "\n".join(lines)


def _create_task(dsn: str | None) -> tuple[str, UUID | None]:
    name = _readline("  task name [empty cancels]: ")
    if not name:
        return screen.warning("  ! task creation cancelled"), None

    with db.transaction(dsn) as cur:
        choices = task_actions.task_project_choices(cur, cwd=os.getcwd())
    if not choices.projects:
        try:
            with db.transaction(dsn) as cur:
                task_actions.resolve_task_project(cur, None, cwd=os.getcwd())
        except MashuError as error:
            return screen.warning(f"  ! {error}"), None
    default_project = choices.projects[0]["name"] if len(choices.projects) == 1 else None
    if default_project:
        prompt = f"  project [enter={default_project}; empty cancels]: "
    else:
        names = " / ".join(row["name"] for row in choices.projects)
        prompt = f"  project [{names}; empty cancels]: "
    project_ref = _readline(prompt)
    if project_ref is None or (not project_ref and default_project is None):
        return screen.warning("  ! task creation cancelled"), None
    project_ref = project_ref or default_project
    goal = _readline("  goal [optional]: ")
    if goal is None:
        return screen.warning("  ! task creation cancelled"), None
    request = {"name": name, "project": project_ref, "goal": goal, "cwd": os.getcwd()}
    try:
        with db.transaction(dsn) as cur:
            created = task_actions.create_task(cur, **request, actor=ACTOR)
    except DuplicateTaskError as error:
        print(_duplicate_candidates(error))
        if not _confirm("create it anyway?"):
            return screen.warning("  ! left existing tasks alone"), None
        with db.transaction(dsn) as cur:
            created = task_actions.create_task(cur, **request, actor=ACTOR, force=True)
    task_id = _task_id(created)
    return screen.success(f"  ✓ created task  {_short(task_id)}"), task_id


def _create_project(dsn: str | None) -> tuple[str, UUID | None]:
    name = _readline("  project name [empty cancels]: ")
    if not name:
        return screen.warning("  ! project creation cancelled"), None
    folder = _readline("  folder whose sessions it serves [optional]: ")
    if folder is None:
        return screen.warning("  ! project creation cancelled"), None
    with db.transaction(dsn) as cur:
        created = projects.create_project(cur, name=name, path=folder or None, actor=ACTOR)
    note = screen.success(f"  ✓ created project  {_short(created['project_id'])}")
    return note, created["project_id"]


def _replacement(
    label: str, current: str | None, *, clearable: bool = True
) -> str | None | screen.Cancelled:
    clearing = "; '-' clears" if clearable else ""
    answer = screen.editline(f"  {label} [edit existing{clearing}]: ", current or "")
    if isinstance(answer, screen.Cancelled):
        return answer
    if answer.text == "":
        return current
    if clearable and answer.text == "-":
        return ""
    return answer.text


def _replacement_list(label: str, current: list[str]) -> list[str] | screen.Cancelled:
    initial = " | ".join(current)
    answer = screen.editline(
        f"  {label} [edit existing; ' | ' separates; '-' clears]: ",
        initial,
    )
    if isinstance(answer, screen.Cancelled):
        return answer
    if answer.text == initial or answer.text == "":
        return current
    if answer.text == "-":
        return []
    return [item.strip() for item in answer.text.split("|") if item.strip()]


def _edit_task(dsn: str | None, row: dict[str, Any]) -> str:
    task, state = row["task"], row["state"]
    name = _replacement("task name", task["name"], clearable=False)
    if isinstance(name, screen.Cancelled):
        return screen.warning("  ! task edit cancelled")
    project_name = _replacement("project", task["project_name"], clearable=False)
    if isinstance(project_name, screen.Cancelled):
        return screen.warning("  ! task edit cancelled")
    goal = _replacement("goal", state.get("goal"))
    if isinstance(goal, screen.Cancelled):
        return screen.warning("  ! task edit cancelled")
    approach = _replacement("approach", state.get("approach"))
    if isinstance(approach, screen.Cancelled):
        return screen.warning("  ! task edit cancelled")
    status = _replacement("status", state.get("status_text"))
    if isinstance(status, screen.Cancelled):
        return screen.warning("  ! task edit cancelled")
    phase = _replacement(f"phase ({', '.join(tasks.PHASES)})", state.get("phase"))
    if isinstance(phase, screen.Cancelled):
        return screen.warning("  ! task edit cancelled")
    open_questions = _replacement_list("open questions", list(state.get("open_questions") or []))
    if isinstance(open_questions, screen.Cancelled):
        return screen.warning("  ! task edit cancelled")
    blockers = _replacement_list("blockers", list(state.get("blockers") or []))
    if isinstance(blockers, screen.Cancelled):
        return screen.warning("  ! task edit cancelled")
    next_actions = _replacement_list("next actions", list(state.get("next_actions") or []))
    if isinstance(next_actions, screen.Cancelled):
        return screen.warning("  ! task edit cancelled")
    with db.transaction(dsn) as cur:
        tasks.task_update(
            cur,
            task["task_id"],
            actor=ACTOR,
            expect_updated_at=state["updated_at"],
            name=name,
            project=project_name,
            goal=goal,
            approach=approach,
            status_text=status,
            phase=phase,
            open_questions=open_questions,
            blockers=blockers,
            next_actions=next_actions,
        )
    return screen.success(f"  ✓ edited task  {_short(task['task_id'])}")


def _edit_project(dsn: str | None, row: dict[str, Any]) -> str:
    name = _replacement("project name", row["name"], clearable=False)
    if isinstance(name, screen.Cancelled):
        return screen.warning("  ! project edit cancelled")
    with db.transaction(dsn) as cur:
        projects.update_project(
            cur,
            row["project_id"],
            name=name or row["name"],
            summary=row.get("summary"),
            actor=ACTOR,
        )
    return screen.success(f"  ✓ edited project  {_short(row['project_id'])}")


def _touch(dsn: str | None, row: dict[str, Any]) -> str:
    task_id = _task_id(row)
    with db.transaction(dsn) as cur:
        tasks.touch(cur, task_id, actor=ACTOR)
    return screen.success(f"  ✓ renewed  {_short(task_id)}")


def _reopen(dsn: str | None, row: dict[str, Any]) -> str:
    task_id = _task_id(row)
    with db.transaction(dsn) as cur:
        tasks.reopen(cur, task_id, actor=ACTOR)
    return screen.success(f"  ✓ reopened  {_short(task_id)}")


def _keys(view: str) -> str:
    return _PROJECT_KEYS if view == "projects" else _TASK_KEYS


@screen.fullscreen
def run(dsn: str | None = None, *, initial_view: str = "active") -> int:
    """Browse and perform the person-owned parts of task and project work."""
    if initial_view not in VIEWS:
        raise ValueError(f"unknown work view {initial_view!r}")
    view, at, query, note = initial_view, 0, "", ""
    selected: dict[str, UUID | None] = {name: None for name in VIEWS}
    order: dict[str, Order] = {name: None for name in VIEWS}

    while True:
        try:
            all_rows = _load(dsn, view)
        except MashuError as error:
            print(error)
            return 1
        rows = _ordered(_filtered(all_rows, view, query), order[view])
        preserved = _find(rows, selected[view], view)
        if preserved is not None:
            at = preserved
        elif rows:
            at = max(0, min(at, len(rows) - 1))
            selected[view] = _row_id(view, rows[at])
        else:
            at = 0

        head = _heading(view, len(rows), len(all_rows), query, order[view])
        screen.paint(
            _screen_text(rows, at, view, note, total=len(all_rows), query=query, order=order[view])
        )
        key = screen.getkey()
        note = ""

        if key == "q":
            raise screen.Quit()
        if key == "?":
            _help()
            continue
        if key in _VIEW_KEYS:
            view, at, query = _VIEW_KEYS[key], 0, ""
            continue
        if key == "/":
            searched = _search(query)
            if searched is not None:
                query, at = searched, 0
            continue
        if key in ("s", "v"):
            order[view] = _next_order(order[view], _sorts(view), key)
            continue
        if key == "left":
            if query:
                query, at = "", 0
                continue
            return 0

        if key == "n":
            try:
                if view == "projects":
                    note, made = _create_project(dsn)
                    if made:
                        selected["projects"] = made
                else:
                    note, made = _create_task(dsn)
                    if made:
                        view, query, at = "active", "", 0
                        selected["active"] = made
            except MashuError as error:
                note = screen.danger(f"  ✗ {error}")
            continue
        if not rows:
            continue

        row = rows[at]
        step = max(1, screen.list_room(head, _keys(view), len(rows)))
        if key in ("up", "k"):
            at = max(0, at - 1)
        elif key in ("down", "j"):
            at = min(len(rows) - 1, at + 1)
        elif key == "home":
            at = 0
        elif key == "end":
            at = len(rows) - 1
        elif key == "pageup":
            at = max(0, at - step)
        elif key == "pagedown":
            at = min(len(rows) - 1, at + step)
        elif key == "enter":
            _show_detail(row, view)
            continue
        else:
            try:
                if view in ("active", "dormant") and key == "t":
                    note = _touch(dsn, row)
                elif view in ("active", "dormant") and key == "e":
                    note = _edit_task(dsn, row)
                elif view in ("active", "dormant") and key == "c":
                    result = close_ui.run(dsn, task_id=_task_id(row), return_result=True)
                    note = result.note
                elif view == "closed" and key == "o":
                    note = _reopen(dsn, row)
                elif view == "projects" and key == "e":
                    note = _edit_project(dsn, row)
            except MashuError as error:
                note = screen.danger(f"  ✗ {error}")
            continue
        selected[view] = _row_id(view, rows[at])
