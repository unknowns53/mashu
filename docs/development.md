# Development and internals

English | [日本語](development.ja.md)

[README](../README.md) | [Setup](setup.md) | [Usage](usage.md) | [Reference](reference.md)

## Contents

- [How the desktop app works](#how-the-desktop-app-works)
- [Building locally](#building-locally)
- [Tests](#tests)
- [Releases](#releases)
- [Changing specifications](#changing-specifications)
- [Repository layout](#repository-layout)

## How the desktop app works

`desktop/` is a Tauri 2 application. It launches `mashu desktop-backend` as a child process and exchanges requests and responses as line-delimited JSON over stdin and stdout. One database connection stays open and is reused across requests so remote databases like Neon do not incur per-request connection overhead. `mashu serve` reuses its connection in the same way. Writes go through the same functions as the TUI (`review_actions`, `memory_actions`, `task_actions`, `application`), so version checks and capacity limits behave identically to the TUI.

For update steps via the app and scripts, see [Updating](usage.md#updating).

<details>
<summary>Search order for the mashu executable and first-run or error screens</summary>

The app checks these locations in order for the `mashu` executable.

1. The `MASHU_EXE` environment variable
2. For development builds started with `cargo run`, `mashu` inside `.venv` of the checkout it was built from
3. `mashu` inside `.venv` of the checkout configured under Settings > Updates > Version
4. For local release builds, `mashu` inside the checkout containing that app binary
5. `mashu` on `PATH` or in `~/.local/bin`. If it is a symlink into a checkout's `.venv`, that checkout becomes the update target

If none are found, the app displays the setup screen described in [Installing with the desktop app](../README.md#installing-with-the-desktop-app). If the checkout exists but the database does not, it shows Create the database. If PostgreSQL cannot be reached, it shows Try again. When no checkout is saved in settings, the app uses the checkout reported by the backend, or lets you specify one on the same screen if unknown. When configured for a database other than the default, the app shows instructions instead of creating it.

</details>

<details>
<summary>Notification polling and start-at-login internals</summary>

**Notification polling and string dictionary**

At the top of every hour and whenever Check now is pressed, the app queries the database and posts an OS notification if the count of pending candidates, proposals, or close proposals increased. Services like Neon suspend compute after 5 minutes of inactivity, so polling more frequently would prevent suspension. Aligning checks to the hour avoids multiple machines sharing a database waking it at different times. The tray icon tooltip displays each pending count. UI strings live in `desktop/ui/i18n.js`, keyed by the database and CLI names (`admit`, `dormant`, and so on).

**Start at login**

Start at login registers a LaunchAgent at `~/Library/LaunchAgents/dev.mashu.desktop.plist` on macOS (the configuration file macOS reads to launch programs at login) and an entry under `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` in the Windows registry. Because the entry records the executable path at the time it was enabled, moving the app while enabled would make login try to launch the old location. On every startup, if enabled, the app re-registers its current executable path. Builds launched from inside a checkout skip re-registration so test runs do not overwrite an installed app's login entry.

</details>

## Building locally

Requires Rust, plus WebView2 on Windows.

~~~bash
cd desktop/src-tauri
cargo run
~~~

Mac release artifacts apply an ad-hoc signature to the entire `.app` bundle. Without it, downloaded bundles report as damaged and fail to open.

## Tests

~~~bash
uv run pytest -q
uv run ruff check
uv run ruff format
~~~

Tests run against a real PostgreSQL instance and create a fresh test database per run. The default test database name is `mashu_test`, overridable via `MASHU_TEST_DB`. Tests share one database and clear tables with `DELETE` before each test. `TRUNCATE` is avoided because it recreates table files and increases `fsync` volume on PostgreSQL checkpoints. Because clearing append-only tables temporarily disables triggers with `session_replication_role = replica`, the PostgreSQL role running tests must have superuser privileges.

On pushes to `main` and pull requests, GitHub Actions CI (`.github/workflows/ci.yml`) runs `ruff` checks and tests on Ubuntu (Python 3.11 and 3.13) and Windows (Python 3.13), each against PostgreSQL 17.

Use these guidelines when adding tests.

- Extend existing tests before writing new ones
- Build state through shared fixtures in `conftest`
- Verify each invariant at one layer only (MCP, service, or database)
- Assert database state rather than UI or CLI wording

Do not add tests for inputs or states that real callers (MCP tools, CLI, TUI, git hooks) never construct. Do not add tests that only verify TUI layout (column widths, cursor position, terminal height, ANSI codes) or key navigation. Only `conftest` at session start and the `admin merge-from` test (which needs two stores) may create databases. Because creating a database triggers hundreds of PostgreSQL `fsync` calls, do not add tests that create extra databases, such as simulating older schemas.

## Releases

The version number lives only in `__version__` inside `src/mashu/__init__.py`, and `pyproject.toml` reads it from there. Versions use SemVer. Numeric versions like `3.0.1` are stable releases, while suffixes `-alpha.N`, `-beta.N`, and `-rc.N` (such as `3.1.0-beta.2`) mark prereleases. Only these three prerelease labels are used because Python parses them cleanly (`3.1.0-beta.2` maps to `3.1.0b2`).

Create a release from a `main` checkout with `tools/release.sh <version>`. The script updates the version, commits and pushes to `main`, waits for CI on `main` to pass, and pushes the `v<version>` tag. Tag CI verifies that the tag matches `__version__` and that the commit is on `main` with passing CI, then creates a draft GitHub Release. It builds the Mac and Windows apps, attaches the update artifacts, their signatures, and `latest.json` covering both platforms, adds `SHA256SUMS` (verified by `tools/update.sh` and `tools/update.ps1`), and publishes the release.

<details>
<summary>Prerelease handling and signing setup on forks</summary>

Tags whose version contains `-` are published as prereleases and are not marked Latest. Because the app updater reads `latest.json` from the Latest release, publishing a prerelease does not change what users receive from in-app updates (see [Updating](usage.md#updating)). Once a stable release is published, prereleases whose base version before `-` is less than or equal to that stable version are no longer selected even by `--pre`. CI therefore deletes those `v`-prefixed prereleases along with their tags. For example, publishing `v4.2.0` deletes `v4.2.0-beta.1` while keeping `v4.2.1-beta.1`.

Tag CI rewrites the updater endpoint in `tauri.conf.json` to point at `latest.json` in the repository being built. To release from a fork, put your signing public key in `pubkey` inside `tauri.conf.json` and store your matching private key in repository secret `TAURI_SIGNING_PRIVATE_KEY` (plus `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` if passphrase-protected). The updater checks artifact signatures against the public key in `tauri.conf.json`, and app builds fail if the signing secret is missing.

</details>

## Changing specifications

Update code and the corresponding specification files under `docs/` in the same commit. Specifications record only the current specification and its rationale, without keeping withdrawn designs or historical digressions.

## Repository layout

~~~text
docs/setup.md                Per-agent connection, hooks, and remote access
docs/usage.md                Daily operations, updates, delivery, Projects, Topics, and Tasks
docs/reference.md            MCP tools, agent rules, CLI commands, and environment variables
docs/development.md          Desktop app internals, local builds, tests, and releases
docs/memory.md               Memory specification
docs/project-state.md        Project State specification
migrations/                  Numbered SQL migrations run in order by mashu admin migrate
src/mashu/                   Implementation (remote.py handles serve --http authentication)
Dockerfile                   Container running serve --http
desktop/                     Tauri desktop app (src-tauri/ is Rust, ui/ is frontend)
uramashu/                    Uramashu (separately distributed uramashu.pyz)
tests/                       Tests running against real PostgreSQL
tools/sessionstart_guard.py  SessionStart hook
tools/pretooluse_guard.py    PreToolUse hook showing rules for topics bound to actions
tools/release.sh             Version bump, tagging, and GitHub Release creation
tools/update.sh, update.ps1  Update checkout and app to a release (--pre for prereleases)
hooks/                       pre-commit and commit-msg hooks
.github/workflows/ci.yml     GitHub Actions CI
~~~
