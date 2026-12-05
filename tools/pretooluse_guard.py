#!/usr/bin/env python3
"""Add the rules of the topic linked to a tool call's action to the call as a warning.

The call is not stopped.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile

from sessionstart_guard import mashu_command

#: Which judgement a tool carries out, for the tools the client itself ships.
ACTIONS = {
    "Task": "delegate",
    "Agent": "delegate",
    "SendMessage": "delegate",
}

#: External tools and wrappers are configured per installation.
ACTIONS_FILE = ".mashu-guard-actions"
ACTIONS_ENV_VAR = "MASHU_GUARD_ACTIONS"

#: A tool is matched whole, a command searched.
SUBJECTS = ("tool", "command")


def actions_path() -> pathlib.Path | None:
    override = os.environ.get(ACTIONS_ENV_VAR)
    if override:
        path = pathlib.Path(override).expanduser()
        return path if path.exists() else None
    for parent in pathlib.Path(__file__).resolve().parents:
        candidate = parent / ACTIONS_FILE
        if candidate.exists():
            return candidate
    return None


def rules() -> list[tuple[str, str, str]]:
    """The configured rules as (subject, expression, judgement), in reading order."""
    path = actions_path()
    if path is None:
        return []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out: list[tuple[str, str, str]] = []
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        named, _, rest = line.partition(" ")
        subject, _, expression = rest.strip().partition(" ")
        expression = expression.strip()
        if subject not in SUBJECTS or not expression:
            continue
        if subject == "command":
            try:
                re.compile(expression)
            except re.error:
                continue
        out.append((subject, expression, named))
    return out


MARKERS = pathlib.Path(tempfile.gettempdir()) / "mashu-guard"

#: What a completed compaction leaves in the transcript.
COMPACTED = '"isCompactSummary":true'

#: Appended by the earlier guard once a follow-up was recorded; such a marker also stays silent.
FOLLOWED = ".followed"


#: Heads the rules the SessionStart hook redelivers after a compaction (mashu.cli.REREAD_HEADING).
REREAD_HEADING = "topic rules this session used before the compaction"

#: The redelivery runs as this hook; a quote of the heading elsewhere is not a delivery.
REDELIVERED_BY = "SessionStart:compact"


def history(transcript: str | None, action: str) -> tuple[int, bool]:
    """How many times this session has been compacted, and whether the opening after the
    last compaction already carried the rules of the topic this action leads to."""
    if not transcript:
        return 0, False
    compactions, reread = 0, False
    before = f"(applies before: {action})"
    try:
        with open(transcript, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if COMPACTED in line:
                    compactions, reread = compactions + 1, False
                elif REDELIVERED_BY in line and REREAD_HEADING in line and before in line:
                    reread = True
    except OSError:
        # If the transcript cannot be read, preserve the previous generation.
        return 0, False
    return compactions, reread


def action_for(event: dict) -> str | None:
    """The judgement this call carries out, or nothing if it carries none."""
    tool = event.get("tool_name", "")
    configured = rules()
    if tool:
        if tool in ACTIONS:
            return ACTIONS[tool]
        for subject, expression, named in configured:
            if subject == "tool" and expression == tool:
                return named
    command = (event.get("tool_input") or {}).get("command") or ""
    if not command:
        return None
    for subject, expression, named in configured:
        if subject == "command" and re.search(expression, command):
            return named
    return None


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return 0

    action = action_for(event)
    if not action:
        return 0

    # The id becomes a file name, so nothing in it may name another directory.
    session = re.sub(r"[^A-Za-z0-9_-]", "_", str(event.get("session_id") or "unknown"))
    compactions, reread = history(event.get("transcript_path"), action)
    marker = MARKERS / f"{session}.{action}.{compactions}"
    # The rules are shown once per session and compaction; a stop on every first call
    # cost more tempo than it saved.
    if marker.exists() or marker.with_name(marker.name + FOLLOWED).exists():
        return 0
    if reread:
        # The compaction's opening already put this topic's rules back in the context.
        MARKERS.mkdir(parents=True, exist_ok=True)
        marker.write_text(json.dumps({"topic": None, "reread": True}), encoding="utf-8")
        return 0

    # The project is routed from the session's directory, which the hook may not run in.
    where = event.get("cwd")
    if not where or not pathlib.Path(where).is_dir():
        where = None

    try:
        done = subprocess.run(
            [*mashu_command(), "guard", "--json", "--", action],
            capture_output=True,
            text=True,
            timeout=20,
            cwd=where,
        )
    except (OSError, subprocess.SubprocessError):
        # A guard that cannot run does not block the work.
        return 0

    if done.returncode != 2 or not done.stdout.strip():
        return 0

    try:
        pinned = json.loads(done.stdout)
    except json.JSONDecodeError:
        return 0

    topic = pinned[0].get("topic") if pinned else None
    MARKERS.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps({"topic": topic}), encoding="utf-8")

    lines = [
        f"Mashu topic '{topic}' applies to this {action}. "
        "The call goes ahead; check it against these rules.",
        "",
    ]
    for row in pinned:
        lines.append(row["content"])
        lines.append("")

    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "additionalContext": "\n".join(lines).rstrip(),
                }
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
