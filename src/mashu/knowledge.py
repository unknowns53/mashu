"""Read the long-form notes that topic sources point at, from whichever store holds them.

Mashu keeps only the locator; the note itself stays in the user's knowledge store. A store is
chosen by configuration, so a server without the user's disk can read the same locators from
a copy elsewhere: a Google Drive folder that the vault syncs to is the first such copy.

A write never waits for approval; it keeps the text it replaced in the store itself, so the
note's content stays out of the database and the change can be undone afterwards.
"""

from __future__ import annotations

import datetime
import hashlib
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
#: Where the local vault keeps the text a write replaced; a dot folder, so search passes it by.
HISTORY_DIR = ".mashu-history"
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")


@dataclass(frozen=True)
class Note:
    locator: str
    text: str
    truncated: bool
    #: Set only when the whole note was returned, since only that may be written back whole.
    version: str | None


@dataclass(frozen=True)
class Written:
    locator: str
    store: str
    created: bool
    version: str
    previous: str | None
    #: Where the replaced text is kept: a vault locator, or a Drive revision id.
    kept: str | None


class Store(Protocol):
    """A place that holds notes under relative paths."""

    name: str

    def read(self, parts: tuple[str, ...]) -> tuple[str, str]: ...

    def write(self, parts: tuple[str, ...], text: str, version: str | None) -> Written: ...

    def search(self, query: str, limit: int) -> list[str]: ...


def _changed(locator: str) -> MashuError:
    return MashuError(
        f"'{locator}' changed since it was read; read it again and write from that version"
    )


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

    def _path(self, parts: tuple[str, ...]) -> pathlib.Path:
        located = vault.resolve("/".join(parts), self.root)
        path = located.path
        # Obsidian links leave off the .md that the file on disk carries.
        if not path.is_file() and not path.suffix:
            path = path.with_name(path.name + ".md")
            # The added suffix can name a link of its own, which may still lead out.
            if not path.resolve().is_relative_to(self.root.resolve()):
                raise MashuError(f"'{'/'.join(parts)}' leads out of the vault")
        return path

    @staticmethod
    def _version(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()[:16]

    def read(self, parts: tuple[str, ...]) -> tuple[str, str]:
        path = self._path(parts)
        if not path.is_file():
            raise MashuError(f"'{'/'.join(parts)}' is not a note in the vault")
        data = path.read_bytes()
        return data.decode("utf-8", errors="replace"), self._version(data)

    def write(self, parts: tuple[str, ...], text: str, version: str | None) -> Written:
        locator = "/".join(parts)
        path = self._path(parts)
        if not path.suffix:
            path = path.with_name(path.name + ".md")
        kept = None
        if version is None:
            if path.exists():
                raise MashuError(f"'{locator}' already exists; read it and pass its version")
            if not path.parent.is_dir():
                raise MashuError(f"'{locator}' names a folder that is not in the vault")
        else:
            if not path.is_file():
                raise MashuError(f"'{locator}' is not a note in the vault")
            old = path.read_bytes()
            if self._version(old) != version:
                raise _changed(locator)
            stamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%SZ")
            relative = path.relative_to(self.root)
            backup = self.root / HISTORY_DIR / f"{stamp}-{version}" / relative
            backup.parent.mkdir(parents=True, exist_ok=True)
            backup.write_bytes(old)
            kept = backup.relative_to(self.root).as_posix()
        data = text.encode("utf-8")
        # Written beside the note and renamed over it, so Obsidian never sees half a file.
        temporary = path.with_name(f".{path.name}.mashu-write")
        temporary.write_bytes(data)
        os.replace(temporary, path)
        return Written(
            locator=path.relative_to(self.root).as_posix(),
            store=self.name,
            created=version is None,
            version=self._version(data),
            previous=version,
            kept=kept,
        )

    def search(self, query: str, limit: int) -> list[str]:
        needle = query.casefold()
        root = self.root.resolve()
        hits: list[str] = []
        for path in sorted(root.rglob("*.md")):
            relative = path.relative_to(root)
            if any(part.startswith(".") for part in relative.parts):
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


#: The user's own Drive, reached with a refresh token they granted once with `admin drive-auth`.
CLIENT_ID_ENV_VAR = "MASHU_DRIVE_CLIENT_ID"
CLIENT_SECRET_ENV_VAR = "MASHU_DRIVE_CLIENT_SECRET"
REFRESH_TOKEN_ENV_VAR = "MASHU_DRIVE_REFRESH_TOKEN"
GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
# drive.file would see only files this app made, not the vault already there, and
# drive.readonly cannot write, so the full scope is the narrowest that reads and writes the vault.
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive"


@dataclass(frozen=True)
class UserCredentials:
    client_id: str
    client_secret: str
    refresh_token: str

    @classmethod
    def from_environment(cls) -> UserCredentials | None:
        values = [
            os.environ.get(name, "").strip()
            for name in (CLIENT_ID_ENV_VAR, CLIENT_SECRET_ENV_VAR, REFRESH_TOKEN_ENV_VAR)
        ]
        if not any(values):
            return None
        if not all(values):
            raise MashuError(
                f"set all of {CLIENT_ID_ENV_VAR}, {CLIENT_SECRET_ENV_VAR} and "
                f"{REFRESH_TOKEN_ENV_VAR} to reach Drive as the user, or none of them"
            )
        return cls(*values)


def exchange(fields: dict[str, str]) -> dict:
    """Post to Google's token endpoint; the reply is kept out of every error message."""
    body = urllib.parse.urlencode(fields).encode()
    request = urllib.request.Request(GOOGLE_TOKEN, data=body, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=30) as reply:
            return json.load(reply)
    except urllib.error.HTTPError as error:
        reason = json.loads(error.read() or b"{}").get("error", error.code)
        hint = (
            "; the grant was revoked or has expired, so run 'mashu admin drive-auth' again"
            if reason == "invalid_grant"
            else ""
        )
        raise MashuError(f"Google refused the Drive sign-in ({reason}){hint}") from error
    except urllib.error.URLError as error:
        raise MashuError(f"Google could not be reached ({error.reason})") from error


class DriveFolder:
    """A Google Drive folder, read as the user when their grant is configured, else as the
    service account the server runs as.

    Paths are walked down from the folder, and search drops what lies outside it, so a locator
    cannot leave the folder whichever account reaches it.
    """

    name = "drive"
    API = "https://www.googleapis.com/drive/v3/files"
    UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
    # The full scope, since writes need it; what the account reaches is still only what is shared.
    TOKEN = (
        "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/"
        "token?scopes=https://www.googleapis.com/auth/drive"
    )
    FOLDER = "application/vnd.google-apps.folder"

    def __init__(self, folder_id: str, user: UserCredentials | None = None):
        self.folder_id = folder_id
        self.user = user
        self._token: str | None = None

    def _bearer(self) -> str:
        if self._token is None and self.user is not None:
            self._token = exchange(
                {
                    "grant_type": "refresh_token",
                    "client_id": self.user.client_id,
                    "client_secret": self.user.client_secret,
                    "refresh_token": self.user.refresh_token,
                }
            )["access_token"]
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

    def _get(
        self,
        url: str,
        params: dict[str, str],
        *,
        hidden_ok: bool = False,
        method: str = "GET",
        body: bytes | None = None,
        content_type: str | None = None,
    ) -> bytes | None:
        query = urllib.parse.urlencode({**params, "supportsAllDrives": "true"})
        for attempt in (0, 1):
            headers = {"Authorization": f"Bearer {self._bearer()}"}
            if content_type:
                headers["Content-Type"] = content_type
            request = urllib.request.Request(
                f"{url}?{query}", data=body, headers=headers, method=method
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
                detail = error.read().decode("utf-8", "replace")
                if "storageQuotaExceeded" in detail and self.user is not None:
                    full = "Drive refused the write: the Drive is out of storage"
                    raise MashuError(full) from error
                if "storageQuotaExceeded" in detail:
                    raise MashuError(
                        "Drive refused a new file: a service account has no storage of its own, "
                        "so it can create notes only in a shared drive; set the user's grant "
                        f"({REFRESH_TOKEN_ENV_VAR}) to create them in the user's own Drive"
                    ) from error
                if error.code == 403 and method != "GET":
                    raise MashuError(
                        "Drive refused the write: share the folder with the server's service "
                        "account as an editor"
                    ) from error
                refused = f"Drive refused the request ({error.code} {error.reason})"
                raise MashuError(refused) from error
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
        found = self._list(q, "id,name,mimeType,headRevisionId", limit=2)
        return found[0] if found else None

    def _folder(self, parts: tuple[str, ...]) -> str:
        """The id of the folder these parts lead down to from the shared folder."""
        parent = self.folder_id
        for part in parts:
            found = self._child(parent, part)
            if found is None or found["mimeType"] != self.FOLDER:
                raise MashuError(f"'{'/'.join(parts)}' is not a folder in the Drive folder")
            parent = found["id"]
        return parent

    def _file(self, parts: tuple[str, ...]) -> dict | None:
        """The note's metadata, trying the name with .md when it has no suffix."""
        parent = self._folder(parts[:-1])
        found = self._child(parent, parts[-1])
        if found is None and not pathlib.PurePosixPath(parts[-1]).suffix:
            found = self._child(parent, parts[-1] + ".md")
        if found is not None and found["mimeType"] == self.FOLDER:
            raise MashuError(f"'{'/'.join(parts)}' is a folder, not a note")
        return found

    def read(self, parts: tuple[str, ...]) -> tuple[str, str]:
        try:
            found = self._file(parts)
        except MashuError:
            found = None
        if found is None:
            raise MashuError(f"'{'/'.join(parts)}' is not a note in the Drive folder")
        text = self._get(f"{self.API}/{found['id']}", {"alt": "media"}).decode("utf-8", "replace")
        return text, found.get("headRevisionId") or ""

    def write(self, parts: tuple[str, ...], text: str, version: str | None) -> Written:
        locator = "/".join(parts)
        found = self._file(parts)
        data = text.encode("utf-8")
        fields = {"fields": "id,name,headRevisionId"}
        if version is None:
            if found is not None:
                raise MashuError(f"'{locator}' already exists; read it and pass its version")
            name = parts[-1] if pathlib.PurePosixPath(parts[-1]).suffix else parts[-1] + ".md"
            boundary = "mashu-" + hashlib.sha256(data).hexdigest()[:24]
            metadata = {"name": name, "parents": [self._folder(parts[:-1])]}
            body = (
                (
                    f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
                    f"{json.dumps(metadata)}\r\n--{boundary}\r\n"
                    "Content-Type: text/markdown; charset=UTF-8\r\n\r\n"
                ).encode()
                + data
                + f"\r\n--{boundary}--".encode()
            )
            answer = self._get(
                self.UPLOAD,
                {"uploadType": "multipart", **fields},
                method="POST",
                body=body,
                content_type=f"multipart/related; boundary={boundary}",
            )
            kept = None
        else:
            if found is None:
                raise MashuError(f"'{locator}' is not a note in the Drive folder")
            # Drive offers no conditional upload, so the version is checked just before it.
            if found.get("headRevisionId") != version:
                raise _changed(locator)
            answer = self._get(
                f"{self.UPLOAD}/{found['id']}",
                {"uploadType": "media", **fields},
                method="PATCH",
                body=data,
                content_type="text/markdown; charset=UTF-8",
            )
            # Drive drops old revisions of a file after 30 days unless one is kept.
            self._get(
                f"{self.API}/{found['id']}/revisions/{version}",
                {"fields": "id"},
                method="PATCH",
                body=json.dumps({"keepForever": True}).encode(),
                content_type="application/json",
                hidden_ok=True,
            )
            kept = version
        written = json.loads(answer)
        path = "/".join((*parts[:-1], written["name"]))
        return Written(
            locator=path,
            store=self.name,
            created=version is None,
            version=written.get("headRevisionId") or "",
            previous=version,
            kept=kept,
        )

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
        # The user's own account sees their whole Drive, so more is listed for the folder's share.
        for file in self._list(q, "id,name,parents", limit=1000):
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
        return DriveFolder(folder, UserCredentials.from_environment())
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
    whole, version = _required(chosen or store()).read(parts)
    text = section(whole, fragment, locator)
    truncated = len(text) > TEXT_LIMIT
    return Note(
        locator=locator,
        text=text[:TEXT_LIMIT],
        truncated=truncated,
        version=version if not fragment and not truncated else None,
    )


def write(locator: str, text: str, version: str | None, chosen: Store | None = None) -> Written:
    """Create the note when no version is given, else replace it if it is still that version."""
    parts = vault.relative_parts(locator)
    if vault.split(locator)[1]:
        raise MashuError("a write replaces the whole note, so leave off the #heading")
    if parts[0] == HISTORY_DIR:
        raise MashuError(f"'{HISTORY_DIR}' keeps replaced notes and is not written to")
    if len(text) > TEXT_LIMIT:
        raise MashuError(f"the note is longer than {TEXT_LIMIT} characters")
    return _required(chosen or store()).write(parts, text, version or None)


def search(query: str, limit: int = 10, chosen: Store | None = None) -> list[str]:
    """Locators of notes whose path or text contains the query."""
    query = (query or "").strip()
    if not query:
        raise MashuError("pass words to search for")
    return _required(chosen or store()).search(query, max(1, min(limit, SEARCH_LIMIT)))
