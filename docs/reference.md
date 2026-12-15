# Reference

English | [日本語](reference.ja.md)

[README](../README.md) | [Setup](setup.md) | [Usage](usage.md) | [Development](development.md)

## Contents

- [MCP tools](#mcp-tools)
- [Rules for agents](#rules-for-agents)
- [CLI commands](#cli-commands)
- [Environment variables](#environment-variables)

## MCP tools

Mashu exposes 20 MCP tools. Arguments and limits are documented in each tool's description.

| Category | Tool | Purpose |
|---|---|---|
| Memory | `session_bootstrap` | Call once at session start to receive Memory, Task cards, and Temporary Context |
| Memory | `pain_report` | Record an incident in the Ledger and create a candidate if needed |
| Memory | `memory_list` | List Memory for a Project. Passing `topic` returns that topic's rules and source |
| Memory | `memory_get` | Read a Memory's wording, revisions, provenance, and retirement reason |
| Memory | `memory_admit` | Turn a rule requested by the user into a candidate with the quoted instruction. Admits immediately when Agent approval is on |
| Memory | `memory_nominate` | Create a replacement successor candidate drafted by the agent itself |
| Memory | `memory_change_propose` | Queue an agent-initiated change proposal (`retire`, `replace`, `restore`, `redeliver`) |
| Memory | `memory_change_apply` | Apply a user-approved proposal. When Agent approval is off, replacement proposals are not applied here and wait for user review |
| Memory | `memory_change_instructed` | Propose and apply a user-instructed retire, replace, or restore in one step. When Agent approval is off, replacements stay queued as proposals for user review |
| Memory | `memory_redeliver` | Propose and apply a user-instructed delivery change in one step |
| Memory | `memory_change_withdraw` | Withdraw a proposal that is no longer needed |
| Knowledge | `knowledge_read` | Read a note such as a topic `source` from the configured knowledge store. `#heading` returns only that section |
| Knowledge | `knowledge_search` | Search notes whose path or body contains a term and return relative paths |
| Project State | `project_list` | Inspect Projects, their folders, and Task counts |
| Project State | `task_create` | Check for similar open Tasks and create a new Task |
| Project State | `task_get` | Read full Current State and all user rulings with the user's quotes. Always call before continuing a Task |
| Project State | `task_search` | Search Task names, Current State, and user rulings |
| Project State | `task_checkpoint` | Replace Current State, record or withdraw user rulings, and append artifacts. The only tool an agent uses to update a Task |
| Project State | `task_propose_close` | Propose closing a Task with a reason |
| Project State | `task_withdraw_close_proposal` | Withdraw a close proposal |

## Rules for agents

~~~text
An incident occurred                                 → pain_report (identify existing knowledge with violated_memory_id / ignored_task_id / ignored_source)
User said "remember this"                            → memory_admit
The user asked to retire, replace, or restore a rule  → memory_change_instructed
The user asked to change a rule's delivery scope      → memory_redeliver
Handing off work to the next session                 → task_checkpoint
Work appears complete                                → task_propose_close
~~~

- Use `task_checkpoint` to pass on user rulings and withdrawals, external artifact locations, changes to goal, approach, or blockers, and the state before pausing work. Put progress notes, experiment results, measurements, and rejected alternatives in commits and project documentation.
- As a rule, call `task_checkpoint` once per Task per session before leaving the work. Set `phase` when the current work phase is clear. There is no need to write a checkpoint solely to change `phase`. Additional checkpoints in the same session are allowed when the user makes a new ruling or state changes afterward.
- Once the user has merged or accepted the work, call `task_propose_close`. Run `task_checkpoint` first, since modifying state after proposing close forces re-confirmation on acceptance.
- Keep agent-initiated Memory edits as proposals. Adding Temporary Context, editing Memory directly, and reviewing are reserved for the user.

## CLI commands

Run `mashu <command> --help` for full usage of any command. IDs accept the 8-character prefix shown in lists or any unique prefix of 4 or more characters.

Commands that represent user decisions (`remember`, `retire`, `restore`, `revise`, `deliver`, `review` with `--admit`, `--decline`, `--apply-change`, or `--decline-change`, `task close`, and `task reopen`) refuse to run unless both stdin and stdout are attached to a terminal. `review --withdraw-change` runs without a terminal, except it cannot withdraw a replacement queued under a user instruction. This guard stops agents from executing user decisions from their own shell, while remaining bypassable when a terminal is deliberately attached.

| Command | Purpose |
|---|---|
| `mashu` | Launch the TUI |
| `mashu status` | Show schema status, capacity, pending review counts, recent Ledger entries, suspected delivery failures, unused existing knowledge counts, and presentation counts for topics bound to actions |
| `mashu bootstrap` | Print what a session opened in the current directory will receive and its token count |
| `mashu gui` | Open the read-only browser view |
| `mashu remember` | Add a Memory or Temporary Context directly |
| `mashu pain` | Record an incident |
| `mashu review` | Review candidates and proposals |
| `mashu show REF` | Show one Memory, candidate, Ledger entry, or proposal with provenance and history |
| `mashu memories` | List active Memory. Pass `--retired` to list retired rules and their reasons |
| `mashu ledger` | List Ledger entries in reverse chronological order |
| `mashu revise REF` | Revise a Memory. The previous wording stays recorded as a revision |
| `mashu deliver REF always\|project\|topic` | Change a Memory's delivery scope |
| `mashu retire REF --reason REASON` | Retire a Memory. When a similar rule is later proposed, this reason is shown for confirmation |
| `mashu restore REF --reason REASON` | Restore a retired Memory |
| `mashu project`, `mashu folder`, `mashu topic` | List, edit, and remove Projects, folders, and topics |
| `mashu task` | List and edit Tasks |
| `mashu guard ACTION` | Print rules for the topic bound to ACTION. Invoked by the PreToolUse hook |
| `mashu serve` | Start the MCP server. Pass `--http` for a Streamable HTTP server |
| `mashu desktop-backend` | Spawned as a child process by the desktop app. The app sets `MASHU_DESKTOP_APP=1`, and a backend without it rejects requests to turn Agent approval on |
| `mashu admin migrate` | Apply pending database migrations |
| `mashu admin merge-from SOURCE` | Merge records from another machine's database into the current database while keeping IDs and history. Projects and topics with the same name are merged. Prints counts only until `--apply` is passed |

## Environment variables

| Variable | Purpose |
|---|---|
| `MASHU_DATABASE_URL` | Target PostgreSQL connection string. If unset or equal to the default `dbname=mashu`, Mashu reads a single line from `~/.config/mashu/database-url`, falling back to `dbname=mashu` |
| `MASHU_DATABASE_URL_FILE` | Override the path to the connection string file above |
| `MASHU_AGENT` | Agent name recorded by the MCP server, equivalent to `serve --agent` |
| `MASHU_PUBLIC_URL`, `MASHU_AUTH_SECRET`, `MASHU_LOGIN_PASSWORD`, `MASHU_HTTP_TOKEN` | Public URL, signing key, OAuth password, and fixed bearer token for `serve --http`. See [Connecting remotely](setup.md#connecting-remotely) |
| `MASHU_VAULT_ROOT` | Absolute path to an Obsidian vault. Used to resolve topic `source` paths and as the read target for `knowledge_read` |
| `MASHU_DRIVE_FOLDER_ID` | Google Drive folder ID read by `knowledge_read`. Takes precedence over `MASHU_VAULT_ROOT` when set |
| `MASHU_BANNED_PATTERNS` | Path to the banned-patterns file that rejects matching writes. See [docs/memory.md](memory.md) for how checks work |
| `MASHU_GUARD_ACTIONS` | Path to the rules file used by the PreToolUse hook to resolve actions. Defaults to `.mashu-guard-actions` |
| `MASHU_EXE` | Path to the `mashu` executable launched by the desktop app |
| `MASHU_TEST_DB` | Test database name. Defaults to `mashu_test` |
| Capacity, length, and ruling limit overrides (13 variables) | Override default budgets, rule text length, and per-Task ruling count and character limits. Ignored for any limit that has a row in the database `setting` table (see list below) |
| `MASHU_TASK_LEASE_DAYS` | Task lease (activity window) in days. Defaults to 14 |
| `MASHU_MATCH_THRESHOLD` | Trigram similarity threshold for duplicate and similarity checks. Defaults to 0.45 |

<details>
<summary>Environment variables overriding default capacity, length, and ruling limits (13 variables)</summary>

These variables override defaults only. They have no effect on any limit that already has a value in the database `setting` table.

- `MASHU_TOTAL_CAPACITY`
- `MASHU_CAPACITY`
- `MASHU_ALWAYS_CAPACITY`
- `MASHU_PROJECT_CAPACITY`
- `MASHU_CARD_OVERFLOW_CAPACITY`
- `MASHU_TASK_CARD_CAPACITY`
- `MASHU_TASK_DETAIL_CAPACITY`
- `MASHU_TEMPORARY_CAPACITY`
- `MASHU_TOPIC_CAPACITY`
- `MASHU_CONTENT_LIMIT`
- `MASHU_RULING_COUNT`
- `MASHU_RULING_CHARS`
- `MASHU_RULING_WORDS_CHARS`

</details>
