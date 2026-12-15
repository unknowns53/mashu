# Mashu

English | [日本語](README.ja.md)

Mashu is external memory shared by AI agents such as Claude Code and Codex. It keeps a rule when forgetting it has already caused harm or when the user explicitly asks to keep it. Agents cannot save something just because it might come in handy later. In that sense, Mashu is a record of failures and the rules that came out of them.

Like CLAUDE.md and AGENTS.md, Mashu tells each new session what matters. It lets several CLIs share the same rules and handles four things that instruction files leave to the user.

- **Approval**<br>
Each rule needs an incident report or an explicit instruction from the user. A rule an agent proposes on its own takes effect only after the user approves it.
- **Selective delivery**<br>
A rule can apply to every session, to sessions in a particular directory, or to a particular kind of work.
- **Provenance and history**<br>
Mashu keeps an append-only record of revisions, who approved each change and on whose instructions, and when a rule went unheeded.
- **Work across sessions**<br>
A Task tells the next session where the work stands, what the user decided, and where to find the results.

Longer documents such as design notes and requirements stay in an Obsidian vault or a repository. Mashu stores a reference and reads the original when an agent requests it. See [Topic source](docs/usage.md#topic-source).

## Documentation

| Topic | Where to look |
|---|---|
| Installation and verification | [Desktop app](#installing-with-the-desktop-app) / [Command line](#installing-from-the-command-line) / [Verifying the installation](#verifying-the-installation) |
| Using Mashu from agents | [MCP server and hooks](docs/setup.md) / [Connecting remotely](docs/setup.md#connecting-remotely) |
| Day-to-day operation | [Usage](docs/usage.md) / [Uramashu](docs/usage.md#uramashu) / [Updating](docs/usage.md#updating) |
| Commands and settings | [MCP tools](docs/reference.md#mcp-tools) / [CLI commands](docs/reference.md#cli-commands) / [Environment variables](docs/reference.md#environment-variables) |
| Development | [Building locally](docs/development.md#building-locally) / [Tests](docs/development.md#tests) / [Releases](docs/development.md#releases) |
| Specifications | [Memory](docs/memory.md) / [Project State](docs/project-state.md) |

<details>
<summary>What Mashu stores, when it is delivered, and how long it lasts</summary>

| Kind | Contents | Delivery to new sessions | Lifetime |
|---|---|---|---|
| Memory | Rules to follow. Default limit is 120 characters | Delivered at session start or when a specific kind of work begins | Until retired by the user |
| Task | Current state of work spanning multiple sessions, user rulings, and artifact locations | A card with name, goal, status, phase (when set), and counts is delivered. Full state is read via `task_get` | Until closed by the user. Becomes dormant after 14 days of inactivity and stops being delivered |
| Temporary Context | Time-bounded conditions | Only entries added by the user are delivered at session start | Up to 14 days |
| Ledger | Incident reports, user instructions, and related records | Never delivered | Append-only and permanent |

Tasks belong to a Project. In the specifications, Projects and Tasks together are called Project State. For how rules are promoted into Memory, see [How a rule becomes a Memory](docs/usage.md#how-a-rule-becomes-a-memory). For delivery scopes and budgets, see [How delivery works](docs/usage.md#how-delivery-works).

</details>

## Installation

### Requirements

- PostgreSQL with its standard `pg_trgm` extension. Tested on PostgreSQL 17. `pg_trgm` is used for similarity matching.
- Python 3.11 or later
- [uv](https://docs.astral.sh/uv/)
- git

### Installing with the desktop app

[GitHub Releases](https://github.com/unknowns53/mashu/releases) provides `Mashu_aarch64.app.tar.gz` for Mac (Apple silicon) and the Windows installer `Mashu_<version>_x64-setup.exe` for each stable release. Extracting the Mac archive produces `Mashu.app`.

The builds are not signed with Apple or Microsoft developer certificates. On Mac, the first launch reports an unverified developer, so open System Settings, go to Privacy & Security, and click Open Anyway. On Windows, allow execution through the SmartScreen warning.

On first launch, the app searches for a Mashu checkout. If none is found, it shows a setup screen where you can either point to an existing checkout or have the app install Mashu. Because connecting agents (registering the MCP server and hooks) edits each tool's configuration files, the app does not do it. Follow [Connecting agents and setup](docs/setup.md).

<details>
<summary>Automatic first-launch installation and resume conditions</summary>

When installing from the app, it checks that git, uv, and PostgreSQL are installed and that PostgreSQL is running, showing what is missing and how to install it. When everything is ready, it clones the latest stable release into an empty folder and runs `uv sync --extra mcp`, creates the `mashu` database, and runs `mashu admin migrate` (which applies the SQL migrations to bring the database schema up to date) in order.

If a step fails, selecting the same folder and running Install again resumes from where it stopped. Resuming is allowed only when the folder is a clone of the same repository with no local edits and no commits absent from `origin/main`. When `MASHU_DATABASE_URL` or `~/.config/mashu/database-url` points to a database other than the default, the app skips database creation and runs only `mashu admin migrate`.

</details>

### Installing from the command line

Start PostgreSQL, then run these commands in the cloned directory.

~~~bash
uv sync --extra mcp
createdb mashu
uv run mashu admin migrate
~~~

Mashu connects to `dbname=mashu` by default. Set `MASHU_DATABASE_URL` to use another database. To run `mashu` from any directory, symlink the executable in the virtual environment to a directory on your PATH.

~~~bash
export MASHU_DATABASE_URL='dbname=mashu host=localhost'
ln -s /path/to/mashu/.venv/bin/mashu ~/.local/bin/mashu
~~~

### Verifying the installation

If `mashu status` shows pending migrations at the top, run `mashu admin migrate`. `mashu bootstrap` prints what a session started in the current directory will receive and its token count.

~~~bash
mashu status
mashu bootstrap
mashu --version
~~~

## Using Mashu from agents

Mashu runs as a stdio MCP server. Use this command to register it with Claude Code.

~~~bash
claude mcp add mashu \
  --scope user \
  --env MASHU_DATABASE_URL=dbname=mashu \
  -- /path/to/mashu/.venv/bin/mashu serve --agent claude
~~~

For Windows, Codex, Hermes Agent, and SessionStart and PreToolUse hook configuration, see [Connecting agents and setup](docs/setup.md).

## Operating and updating

Mashu also has a TUI (`mashu`) and a read-only browser view (`mashu gui`). You can [update Mashu](docs/usage.md#updating) from Settings in the desktop app or by running `tools/update.sh` (`tools\update.ps1` on Windows).

## Appendix

*Lake Mashu (摩周湖) has some of the clearest water ever recorded. The name reflects the idea that we should be able to trace what we know all the way back to its source. No rivers flow into or out of the lake. The lake is a closed basin, much as Mashu is a store of knowledge that belongs to no single agent. Lake Mashu is just as famous for its fog. The point of this project is to clear enough of it for people to judge what they can trust.*
