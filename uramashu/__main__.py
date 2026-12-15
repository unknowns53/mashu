"""Uramashu: a local page that shows every open task by project and by when it last changed.

Run it from an environment where Mashu is installed, such as `uv run python uramashu.pyz`.
It only reads the store and writes one self-contained HTML file; running it again rebuilds
the page from the current state.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import tempfile
import webbrowser
from importlib import resources
from pathlib import Path
from typing import Any

#: Replaced once with the task data; the page's own script reads it back from the DOM.
DATA_MARK = "/*URAMASHU_DATA*/null"

DEFAULT_OUT = Path.home() / ".cache" / "mashu" / "uramashu.html"


def _task(row: dict[str, Any]) -> dict[str, Any]:
    """Only what the page shows; approach and rulings stay in the store."""
    task, state = row["task"], row["state"]
    next_actions = state.get("next_actions") or []
    return {
        "id": str(task["task_id"]),
        "name": task["name"],
        "project_id": str(task["project_id"]),
        "project": task["project_name"],
        "activity": row["activity"],
        # A store or Mashu from before phase has no such key, which reads as unspecified.
        "phase": state.get("phase"),
        "updated_at": state["updated_at"].isoformat(),
        "status": state.get("status_text"),
        "goal": state.get("goal"),
        "next": next_actions[0] if next_actions else None,
        "blockers": list(state.get("blockers") or []),
        "questions": list(state.get("open_questions") or []),
    }


def read_tasks() -> list[dict[str, Any]]:
    from mashu import db, tasks

    with db.read_only() as cur:
        return [_task(row) for row in tasks.task_list(cur, activity="open")]


def render(rows: list[dict[str, Any]]) -> str:
    template = resources.files("uramashu_page").joinpath("page.html").read_text(encoding="utf-8")
    payload = {
        "generated_at": dt.datetime.now(dt.UTC).isoformat(),
        "tasks": rows,
    }
    # The JSON sits in a script element, so no "<" may end it or open a comment inside it.
    data = json.dumps(payload, ensure_ascii=False).replace("<", "\\u003c")
    if DATA_MARK not in template:
        raise RuntimeError("the page template lost its data mark")
    return template.replace(DATA_MARK, data, 1)


def write_private(path: Path, text: str) -> None:
    """Write through a new 0600 file and rename it, since the page holds private task text.

    Opening an existing file with a mode leaves its old permissions, so the file is always new.
    """
    path = path.expanduser()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".uramashu-", suffix=".html", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(text)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="uramashu",
        description="Write a local page of every open Mashu task and open it in the browser.",
    )
    parser.add_argument(
        "--out", type=Path, default=DEFAULT_OUT, help=f"where to write (default {DEFAULT_OUT})"
    )
    parser.add_argument("--no-open", action="store_true", help="write the page only")
    args = parser.parse_args(argv)

    try:
        import psycopg

        rows = read_tasks()
    except ImportError:
        print(
            "uramashu needs Mashu: run it as `uv run python uramashu.pyz` where Mashu is set up",
            file=sys.stderr,
        )
        return 1
    except psycopg.Error as error:
        print(f"uramashu: cannot read Mashu: {error}", file=sys.stderr)
        return 1
    out = args.out.expanduser().absolute()
    try:
        write_private(out, render(rows))
    except OSError as error:
        print(f"uramashu: cannot write {out}: {error}", file=sys.stderr)
        return 1
    print(f"wrote {len(rows)} open tasks to {out}")
    if not args.no_open:
        webbrowser.open(out.as_uri())
    return 0


if __name__ == "__main__":
    sys.exit(main())
