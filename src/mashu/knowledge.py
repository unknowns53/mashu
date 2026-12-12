"""Read the long-form notes that topic sources point at, from whichever store holds them.

Mashu keeps only the locator; the note itself stays in the user's knowledge store. A store is
chosen by configuration, so a server without the user's disk can read the same locators from
a copy elsewhere: a Google Drive folder that the vault syncs to is the first such copy.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Protocol

from mashu import config, vault
from mashu.errors import MashuError

#: Characters returned from one note; a long note is cut and says so, not refused.
TEXT_LIMIT = 60_000
SEARCH_LIMIT = 20
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")


@dataclass(frozen=True)
class Note:
    locator: str
    text: str
    truncated: bool


class Store(Protocol):
    """A place that holds notes under relative paths."""

    name: str

    def read(self, parts: tuple[str, ...]) -> str: ...

    def search(self, query: str, limit: int) -> list[str]: ...


def section(text: str, fragment: str | None, locator: str) -> str:
    """The part of a Markdown note under its `#heading`, through the next heading as high."""
    if not fragment:
        return text
    lines = text.splitlines(keepends=True)
    wanted = fragment.strip().casefold()
    for start, line in enumerate(lines):
        found = _HEADING.match(line)
        if not found or found.group(2).strip().casefold() != wanted:
            continue
        level = len(found.group(1))
        end = start + 1
        while end < len(lines):
            nxt = _HEADING.match(lines[end])
            if nxt and len(nxt.group(1)) <= level:
                break
            end += 1
        return "".join(lines[start:end])
    raise MashuError(f"'{locator}' has no heading '{fragment}'")


class LocalVault:
    """The vault on this machine's disk, at MASHU_VAULT_ROOT."""

    name = "vault"

    def __init__(self, root: pathlib.Path):
        self.root = root

    def read(self, parts: tuple[str, ...]) -> str:
        located = vault.resolve("/".join(parts), self.root)
        path = located.path if located else None
        # Obsidian links leave off the .md that the file on disk carries. The .md path is
        # resolved again because a symlink of that name may lead out of the vault.
        if path is not None and not path.is_file() and not path.suffix:
            located = vault.resolve("/".join(parts) + ".md", self.root)
            path = located.path if located else None
        if path is None or not path.is_file():
            raise MashuError(f"'{'/'.join(parts)}' is not a note in the vault")
        return path.read_text(encoding="utf-8", errors="replace")

    def search(self, query: str, limit: int) -> list[str]:
        needle = query.casefold()
        root = self.root.resolve()
        hits: list[str] = []
        for path in sorted(root.rglob("*.md")):
            relative = path.relative_to(root)
            if any(part.startswith(".") for part in relative.parts):
                continue
            # A symlink inside the vault may still lead out of it.
            if not path.resolve().is_relative_to(root):
                continue
            try:
                body = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if needle in relative.as_posix().casefold() or needle in body.casefold():
                hits.append(relative.as_posix())
                if len(hits) >= limit:
                    break
        return hits


class DriveFolder:
    """A Google Drive folder, read as the service account the server runs as.

    The account sees only what the user shared with it, so sharing the one folder is what
    bounds the reach; paths are still walked down from that folder so a locator cannot leave it.
    """

    name = "drive"
    API = "https://www.googleapis.com/drive/v3/files"
    TOKEN = (
        "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/"
        "token?scopes=https://www.googleapis.com/auth/drive.readonly"
    )
    FOLDER = "application/vnd.google-apps.folder"

    def __init__(self, folder_id: str):
        self.folder_id = folder_id
        self._token: str | None = None

    def _bearer(self) -> str:
        if self._token is None:
            request = urllib.request.Request(self.TOKEN, headers={"Metadata-Flavor": "Google"})
            try:
                with urllib.request.urlopen(request, timeout=10) as reply:
                    self._token = json.load(reply)["access_token"]
            except (urllib.error.URLError, KeyError, ValueError) as error:
                raise MashuError(
                    "no Drive token: the Drive store works only where a Google service account "
                    f"is attached, such as Cloud Run ({error})"
                ) from error
        return self._token

    def _get(self, url: str, params: dict[str, str], *, hidden_ok: bool = False) -> bytes | None:
        query = urllib.parse.urlencode({**params, "supportsAllDrives": "true"})
        for attempt in (0, 1):
            request = urllib.request.Request(
                f"{url}?{query}", headers={"Authorization": f"Bearer {self._bearer()}"}
            )
            try:
                with urllib.request.urlopen(request, timeout=30) as reply:
                    return reply.read()
            except urllib.error.HTTPError as error:
                # A token from the metadata server expires within the hour; fetch a new one once.
                if error.code == 401 and attempt == 0:
                    self._token = None
                    continue
                if hidden_ok and error.code in (403, 404):
                    return None
                raise MashuError(f"Drive refused the read ({error.code} {error.reason})") from error
            except urllib.error.URLError as error:
                raise MashuError(f"Drive could not be reached ({error.reason})") from error
        raise MashuError("Drive refused the read")

    def _list(self, q: str, fields: str, limit: int = 100) -> list[dict]:
        answer = self._get(
            self.API,
            {
                "q": q,
                "fields": f"files({fields})",
                "pageSize": str(limit),
                "includeItemsFromAllDrives": "true",
            },
        )
        return json.loads(answer).get("files", [])

    @staticmethod
    def _quoted(value: str) -> str:
        return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"

    def _child(self, parent: str, name: str) -> dict | None:
        q = f"{self._quoted(parent)} in parents and name = {self._quoted(name)} and trashed = false"
        found = self._list(q, "id,name,mimeType", limit=2)
        return found[0] if found else None

    def read(self, parts: tuple[str, ...]) -> str:
        parent = self.folder_id
        for index, part in enumerate(parts):
            last = index == len(parts) - 1
            found = self._child(parent, part)
            if found is None and last and not pathlib.PurePosixPath(part).suffix:
                found = self._child(parent, part + ".md")
            if found is None or (not last and found["mimeType"] != self.FOLDER):
                raise MashuError(f"'{'/'.join(parts)}' is not a note in the Drive folder")
            parent = found["id"]
        if found["mimeType"] == self.FOLDER:
            raise MashuError(f"'{'/'.join(parts)}' is a folder, not a note")
        return self._get(f"{self.API}/{parent}", {"alt": "media"}).decode("utf-8", "replace")

    def _path(self, file: dict, names: dict[str, tuple[str, list[str]]]) -> str | None:
        """The file's path under the folder, or None when it lies outside it."""
        parts = [file["name"]]
        parents = file.get("parents") or []
        for _ in range(32):
            if not parents:
                return None
            parent = parents[0]
            if parent == self.folder_id:
                return "/".join(reversed(parts))
            if parent not in names:
                # A folder above the shared one is not the account's to see, so the walk ends there.
                answer = self._get(
                    f"{self.API}/{parent}", {"fields": "name,parents"}, hidden_ok=True
                )
                meta = json.loads(answer) if answer is not None else {"name": "", "parents": []}
                names[parent] = (meta["name"], meta.get("parents") or [])
            name, parents = names[parent]
            parts.append(name)
        return None

    def search(self, query: str, limit: int) -> list[str]:
        q = (
            f"(name contains {self._quoted(query)} or fullText contains {self._quoted(query)}) "
            f"and mimeType != {self._quoted(self.FOLDER)} and trashed = false"
        )
        names: dict[str, tuple[str, list[str]]] = {}
        hits: list[str] = []
        for file in self._list(q, "id,name,parents", limit=100):
            path = self._path(file, names)
            if path is not None:
                hits.append(path)
                if len(hits) >= limit:
                    break
        return hits


def store() -> Store | None:
    """The configured store: the Drive folder when one is named, else the local vault."""
    folder = os.environ.get("MASHU_DRIVE_FOLDER_ID", "").strip()
    if folder:
        return DriveFolder(folder)
    root = config.vault_root()
    return LocalVault(root) if root is not None else None


def _required(chosen: Store | None) -> Store:
    if chosen is None:
        raise MashuError(
            "no knowledge store is configured: set MASHU_VAULT_ROOT or MASHU_DRIVE_FOLDER_ID"
        )
    return chosen


def read(locator: str, chosen: Store | None = None) -> Note:
    """The note a topic source names, cut to its `#heading` when it has one."""
    parts = vault.relative_parts(locator)
    _, fragment = vault.split(locator)
    text = section(_required(chosen or store()).read(parts), fragment, locator)
    return Note(locator=locator, text=text[:TEXT_LIMIT], truncated=len(text) > TEXT_LIMIT)


def search(query: str, limit: int = 10, chosen: Store | None = None) -> list[str]:
    """Locators of notes whose path or text contains the query."""
    query = (query or "").strip()
    if not query:
        raise MashuError("pass words to search for")
    return _required(chosen or store()).search(query, max(1, min(limit, SEARCH_LIMIT)))
