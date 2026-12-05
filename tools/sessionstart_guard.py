#!/usr/bin/env python3
"""Deliver the Mashu bootstrap payload at session start and after compaction.

After a compaction the payload also carries the rules of the topics the session had read or
been shown by the PreToolUse guard, since the compaction dropped them from its context.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
import sys

_VENV = pathlib.Path(__file__).resolve().parent.parent / ".venv"
if os.name == "nt":
    # A running mashu.exe can be neither deleted nor renamed, so a hook started through it would
    # stop uv sync from rewriting it at an update. python.exe stays as long as the Python version.
    MASHU = _VENV / "Scripts" / "python.exe"
    MASHU_ARGS = ["-m", "mashu"]
else:
    MASHU = _VENV / "bin" / "mashu"
    MASHU_ARGS = []


def mashu_command() -> list[str]:
    return [str(MASHU), *MASHU_ARGS] if MASHU.exists() else ["mashu"]


#: Context preamble used after compaction.
REDELIVERY = (
    "Mashu: 直前の圧縮で、セッション開始時に配信された知識が文脈から落ちた。"
    "以下はその再配信であって、新しい指示ではない。"
)

#: Startup preamble used when the bootstrap is delivered by this hook.
DELIVERY = (
    "Mashu: このセッションに配信される知識。session_bootstrap は済んでいるので、"
    "改めて呼ばなくてよい。"
)


#: How the PreToolUse guard's warning names its topic.
SHOWN = re.compile(r"Mashu topic '([^']+)' applies")


def _named(entry: dict) -> list[str]:
    """The topics one transcript entry read through memory_list or was shown by the guard."""
    names: list[str] = []
    content = (entry.get("message") or {}).get("content")
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict) or block.get("type") != "tool_use":
            continue
        if not str(block.get("name", "")).endswith("memory_list"):
            continue
        topic = (block.get("input") or {}).get("topic")
        if isinstance(topic, str) and topic.strip():
            names.append(topic.strip())
    attachment = entry.get("attachment") or {}
    # Only the guard's own attachment counts: the same words in a message or a summary are
    # someone quoting it, not a delivery.
    if attachment.get("type") == "hook_additional_context":
        for text in attachment.get("content") or []:
            names.extend(SHOWN.findall(str(text)))
    return names


def topics_used(transcript: str | None) -> list[str]:
    """The topics this session read or was shown, in the order first met."""
    if not transcript:
        return []
    names: dict[str, None] = {}
    try:
        with open(transcript, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if "memory_list" not in line and "Mashu topic" not in line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if isinstance(entry, dict):
                    names.update(dict.fromkeys(_named(entry)))
    except OSError:
        return []
    return list(names)


def preamble(source: str) -> str:
    """The line above the opening, chosen by what put the session here."""
    return REDELIVERY if source == "compact" else DELIVERY


def _bootstrap(argv: list[str], where: str | None) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=20, cwd=where)
    except (OSError, subprocess.SubprocessError):
        return None


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        event = {}

    # Resolve project from the session cwd in the hook payload.
    where = event.get("cwd")
    if not where or not pathlib.Path(where).is_dir():
        where = None

    source = str(event.get("source") or "")
    argv = [*mashu_command(), "bootstrap"]
    if source == "compact":
        # `--topic=` keeps a name that starts with '-' from reading as an option.
        argv += [f"--topic={name}" for name in topics_used(event.get("transcript_path"))]

    done = _bootstrap(argv, where)
    if done is not None and done.returncode != 0 and len(argv) > len(mashu_command()) + 1:
        # The topics are an addition; a failure over them must not cost the opening itself.
        done = _bootstrap(argv[: len(mashu_command()) + 1], where)
    if done is None or done.returncode != 0 or not done.stdout.strip():
        return 0

    print(preamble(source))
    print()
    print(done.stdout.rstrip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
