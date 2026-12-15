# Mashu Project State Specification

English | [日本語](project-state.ja.md)

Project State records current work state, user decisions, and artifact locations for work spanning multiple sessions.

For Memory schemas and admission conditions, see the [Memory Specification](memory.md).

[README](../README.md) | [Memory Specification](memory.md) | [Setup](setup.md) | [Usage](usage.md) | [Reference](reference.md)

## Contents

- [Why Project State](#1-why-project-state) / [Boundary with Memory](#3-handling-the-boundary) / [Artifact references](#4-referencing-artifacts)
- [Project](#51-project) / [Task](#52-task) / [Current State](#53-current-state) / [Ruling](#54-ruling-user-decisions) / [Checkpoint](#56-checkpoint)
- [Closing a Task](#6-closing-a-task) / [Activity Lease](#7-activity-lease) / [Bootstrap and budgets](#8-bootstrap-and-unified-token-budgets) / [Write discipline](#9-write-discipline)
- [MCP tools](#121-mcp-tools) / [CLI and app](#122-cli) / [Schema](#13-schema) / [Invariants](#14-invariants) / [Metrics](#15-evaluation-metrics)

## 1. Why Project State

Facts like "for this compound, `_reopt2` is the final structure" change whenever a calculation is re-run, and pipeline paths change the same way. If stored in Memory, they keep getting delivered to every new session after going stale unless the user manually revises or retires them each time.

At the same time, when work moves across multiple machines and CLIs, tested conditions and design rationale scatter across git history, repository documents, Obsidian, and past conversations, forcing every reopened session to dig them up again.

Mashu therefore tracks the state needed to resume work per Task. Because incidents caused by misreading state at resume time are rare, evaluation focuses on stale-state incident counts and the effort required to resume work (Section 15).

An append-only work journal grows longer over time and forces each resume to read more history. Current state and history are therefore stored separately.

## 2. Two kinds of information

Mashu keeps two kinds of information, each with a different purpose.

```text
Mashu
├── Memory          Permanent rules proven to cause real harm when forgotten (docs/memory.md)
└── Project State   Current work state, user rulings, and artifact references (this spec)
```

Memory and Project State have different lifetimes. A single generic type (`type = memory / task / state`) would obscure that distinction.

| Kind | Meaning |
|---|---|
| Memory | Should keep being followed going forward |
| Current State | Last verified to be true as of this timestamp |
| Ruling | Decided by the user at this timestamp (with the user's quote) |

## 3. Handling the boundary

Memory and Project State share one repository, PostgreSQL database, migrations, MCP server, CLI (`mashu`), Project and Route tables, bootstrap, and `event_log`. Budget enforcement, personally identifying information (PII) detection and rejection, and short-ID resolution are also shared.

Because their admission and retirement rules differ, their tables and lifecycles remain separate.

<details>
<summary>Comparing Memory and Project State</summary>

| | Memory | Project State |
|---|---|---|
| Primary goal | Permanent prevention of mistakes | Continuity of ongoing work |
| Basis for entry | Incident report or explicit user instruction | Work starting |
| Primary writer | Direct user action, or agent under explicit instruction | Agent |
| Decision boundary | Agent-initiated changes stay pending. Explicitly instructed writes record provenance, though the server cannot authenticate conversation truth | Routine state updates need no per-write approval |
| Lifetime | Permanent in principle | Short |
| Update frequency | Rare | Frequent |
| Guard against staleness | Review at admission and retirement | Stops delivery when Activity Lease expires |
| Bootstrap | Full push | Index card for active Tasks only. Full Current State via `task_get` |
| History | Revisions | Rulings and their endings (settled, superseded, withdrawn), plus close checkpoints |
| Ending | `retire`, `replace`, `restore` with reason and `retirement_kind` | `close` (user) / `dormant` (lease) |

There is no promotion path from Project State into Memory. If a permanent rule emerges during work, it enters through the normal `pain_report` evidence path or through `memory_admit` under explicit user instruction.

</details>

### 3.1 Trust boundary: explicit instructions and ongoing Project State updates

For admitting, retiring, replacing, or restoring Memory, changes initiated by an agent stay as pending proposals awaiting approval. Under explicit user instruction, an agent may execute retire, restore, and delivery changes directly. Immediate admission and replacement also require Agent approval to be enabled (see [Memory Specification](memory.md#41-admission), Section 4.1).

The instruction is recorded as `user_instruction` with the agent as `actor`. The quoted instruction and conversation reference are an audit trail, and the server cannot authenticate whether the instruction occurred. An agent's own usefulness judgment, confidence, or absence of user objection is not approval.

In Project State, recording a user ruling (Section 5.4) requires quoting the user's words. Because Current State updates frequently, routine updates require no per-write approval.

The next session receives a card showing Task name, goal, status, phase (when set), and detail counts. Full `approach`, `open_questions`, `blockers`, and `next_actions` are fetched via `task_get`.

Three safeguards limit the impact of missing or inaccurate state updates.

1. Bootstrap cards and full Current State are both capped at write time (Section 5.3).
2. Tasks whose Activity Lease has expired are not delivered (Section 7).
3. Every card prints its last verified date, and agents call `task_get` with the full `task_id` before starting work.

There is no guarantee that work performed after the last verified date is reflected in Current State. When the date is old, verify against the repository and artifacts. This instruction is included in both bootstrap output and MCP server instructions.

## 4. Referencing artifacts

Git, Obsidian, repository documents, and experimental datasets remain the sources of truth. Record references to changes and supporting evidence.

```text
result:   Implemented error handling in the parser
evidence: git commit 9d12f5a
```

Never copy diffs, source code, or logs into Mashu. Each field has a character limit (Sections 5.3 and 5.4).

## 5. Project State subsystem

The subsystem consists of six elements: Project, Task, Current State, Ruling, Checkpoint, and Artifact Reference.

### 5.1 Project

A Project owns Tasks and defines the delivery boundary for rules and Task cards in sessions opened under its folders. It usually corresponds to a repository or research stream. Tasks reference their Project via `task.project_id`.

Active Task cards are delivered only to sessions belonging to that Task's Project, never to unrouted sessions.

When a session starts in a directory matching no route, bootstrap returns `project_instruction` explaining that Project rules and Task cards were omitted and can be loaded by passing `project` to `session_bootstrap`. This supports clients like chat gateways that launch servers outside any Project directory. Because the named Project is not persisted across calls, pass it to other tools that accept `project` as well. Folders marked Ignored (no project) were explicitly chosen by the user and do not receive this notice. CLI `mashu bootstrap` also omits this notice because the SessionStart hook prints ahead of it that `session_bootstrap` has already been run.

When `task_create` omits `project`, Mashu assigns the Task to the Project mapped to the session's working directory. Both the desktop app creation form and `mashu project --add <name> --folder <path>` register the Project and its folder route in the same transaction. Adding a folder or marking a folder as ignored rejects any path already assigned to another Project or to ignored rather than overwriting it. Tasks belonging to an archived Project cannot be reopened because an archived Project cannot accept writes. Full Current State is returned only by `task_get` given a Task ID, regardless of Project.

### 5.2 Task

A Task represents a unit of work spanning multiple sessions, such as "Schema implementation", "Literature review", or "Poster revision".

Stored status has only two values: `open` and `closed`. `active` and `dormant` are never stored and are derived from the lease (Section 7).

To prevent duplicate Tasks when `task_search` misses an existing one, `task_create` matches name and goal against open Tasks (including dormant ones) with `pg_trgm` before creating. If similarity meets or exceeds the threshold, Mashu returns the matching candidates so the agent can choose whether to continue an existing Task or explicitly create a new one.

### 5.3 Current State

Current State records where a Task currently stands. Updating replaces the specified fields without keeping prior text.

Replacement is field-by-field: supplied fields are replaced wholesale, omitted fields keep their previous values, and an empty string or empty list clears that field. Mashu does not append inside fields. Because `goal` and `approach` rarely change, requiring every field on every call would let a call meant to update `status_text` silently wipe them out.

```text
goal / approach / status_text / phase / open_questions / blockers / next_actions / updated_at / updated_by
```

`phase` indicates the current stage of work with one of six values: `planned`, `working`, `verifying`, `waiting_user`, `waiting_external`, or `blocked`. It is independent of lifecycle (`open`/`closed` and `active`/`dormant`), close proposals, and `blockers`, and can transition freely between any values. Omitting it preserves the previous value, passing an empty string resets it to unset, and any value outside the enum is rejected. States written before this column existed or left unspecified store `NULL` (unset), and Mashu never guesses a value. Agents specify `phase` when recording a checkpoint upon leaving work, omitting it when unclear. There is no need to write a checkpoint solely to change `phase`. Closing a Task preserves the stored value while hiding it from closed Task displays. Close checkpoints do not store `phase`.

The database or service layer rejects writes that exceed any of these limits.

```text
goal             80 chars
approach        500 chars
status_text     120 chars
open_questions  up to 5 items x 300 chars
blockers        up to 5 items x 300 chars
next_actions    up to 5 items x 300 chars
bootstrap card  200 estimated tokens / Task
full detail     800 estimated tokens / Task
```

Because `goal` and `status_text` are delivered to every session in the Project, their limits are tighter than the other fields. Keep `status_text` to one or two sentences stating where things stand. Leave work history to `git log`, commits and paths to Artifact References, and remaining work to `next_actions`.

Character limits apply only to fields being modified. So that lowering limits does not force unrelated edits to rewrite older fields, database `CHECK` constraints retain the migration 0004 limits.

Limits may be calibrated empirically. A bootstrap card is built strictly from Task name, `goal`, `status_text`, `phase` (only when set), and counts showing whether `approach`, `open_questions`, `blockers`, and `next_actions` are populated. Full detail includes all fields and is never pushed at startup. When longer prose is needed, store the source externally and point to it with an Artifact Reference.

<details>
<summary>MCP responses and over-limit breakdowns</summary>

Successful responses from `task_get`, `task_create`, and `task_checkpoint` include `card_tokens`, `card_limit`, `card_remaining`, `detail_tokens`, and `detail_limit`. Writes exceeding the card budget return structured `field`, `limit`, `actual`, `unit`, `over_by`, and a `breakdown` allocating card tokens across Task name, `goal`, `status_text`, `phase` (when set), detail counts, and line overhead. Because the breakdown sums to the exact card token count, the agent knows which field to trim and by how many tokens without trial and error. When an MCP write is rejected for this reason, nothing is saved, `task_card_write_refused` is logged to `event_log` in a separate transaction, and `refusal_recorded` reports whether logging succeeded.

Per-field limits (character and item counts) are checked across all fields before writing, returning every violation at once in `problems` and `over_limit` (`field`, `limit`, `actual`, `unit`). Rejecting one field at a time would force one round-trip per offending field. MCP tool descriptions include these limits directly from code constants.

Only `task_get` returns full state over MCP. Search results, duplicate candidates, optimistic-concurrency current state, and write responses return only the card view: `goal`, `status_text`, `phase` (when open and set), detail presence and counts, `updated_at`, and `updated_by`. Returning full state on writes would fill context with state the caller did not ask to read, weakening the split between cards and full detail.

</details>

As an exception, work items filed from an incident report (`work` in Section 9) append one entry to `next_actions` via `append_next_action`, preserving other fields and existing items without reading `next_actions` first. Validation and capacity checks match replacement, and `updated_at` advances so any concurrent replacement based on the prior timestamp is rejected.

Multiple sessions can update the same Task concurrently. `task_checkpoint` and user state edits pass the `updated_at` read earlier and reject on mismatch, returning the current state. Last-writer-wins overwrites would silently drop a parallel session's work without trace.

The total Task card budget is enforced per Project at delivery time (Section 8). Enforcing it at creation time would force an agent to ask the user to close another Task before creating a new one.

Bootstrap orders cards by most recent activity first. Once the budget fills, remaining Tasks appear in a separate overflow section with short ID, name, and last activity date only. Write responses include `card_share` and list any Tasks pushed out of full cards under `unseated`. Exceeding an individual card cap (200 tokens) or full detail cap (800 tokens) rejects the write without truncating.

When an existing card or full detail already exceeds a limit (for example, after lowering limits), an edit that still exceeds the limit is allowed only if every still-over-limit item strictly decreases in token count, allowing gradual shortening.

### 5.4 Ruling (user decisions)

Besides Current State, the only decisions a Task carries into the next session are what the user decided or rejected for that work.

```text
ruling:              task_id / ruling / user_instruction (300) / created_at / created_by
ruling_withdrawal:   ruling_id / user_instruction (300) / created_at / created_by
ruling_settlement:   ruling_id / settled_in (500) / note (300) / created_at / created_by
ruling_supersession: ruling_id / supersedes_id / created_at / created_by
```

`ruling` is the agent's concise restatement of the user's decision, and `user_instruction` is a short quote of the user's words. Both are required. Like `user_instruction` in Memory, the quote is an audit record and the server does not authenticate conversation truth (Section 3.1). An agent's own judgment is not a ruling and belongs in replaceable `approach`.

<details>
<summary>Why rulings are limited to user decisions</summary>

When agents appended attempts and decisions freely, measurement-heavy Tasks accumulated a dozen or more rows per day, too many for the user to inspect. Even with count caps, agents replaced unrelated past decisions or bundled multiple decisions into one entry.

Agent-chosen measurement parameters also appeared alongside user decisions in `task_get`, leading later sessions to mistake them for agreed specifications, while session logs were what people actually used to inspect experiments. Experiment logs therefore stay in session transcripts and project docs, and Mashu rulings are restricted to user decisions.

</details>

The active ruling limit per Task (`ruling_count`, default 10) and per-ruling character limit (`ruling_chars`, default 120) can be changed under Settings > Delivery > Delivery limits. Writes exceeding `ruling_count` are rejected unless the same write ends (settles, supersedes, or withdraws) at least as many rulings as it adds. The cap applies to the post-write count, so writes that do not increase the count succeed even when already over cap. Lowering the cap deletes no existing rulings. Rejections are counted as `ruling_cap_refused` in `event_log` (Section 15).

**Rulings end in three ways.** Each ruling can end at most once, enforced exclusively by database triggers and the service layer.

- **Withdrawal (`withdraw_rulings` -> `ruling_withdrawal`)** — When the user retracts the decision itself. Requires the user's words about each withdrawn ruling. Rejects withdrawing a ruling using the same quote as a ruling being added in the same write, preventing one instruction from evicting an unrelated ruling. Quote equality compares after NFKC normalization, collapsing whitespace runs, and stripping leading/trailing whitespace and trailing punctuation.
- **Settlement (`settle_rulings` -> `ruling_settlement`)** — When an adopted specification has landed in an external source of truth (code, documentation, skill, or Memory), or a one-off procedural instruction has finished. Requires `settled_in` pointing to the destination or proof of completion (commit, file, doc, memory ID, with home directories normalized to `~`). Rejected proposals and unimplemented constraints leave no trace in code, so do not settle them unless written into documentation and linked there.
- **Supersession (`rulings[].supersedes` -> `ruling_supersession`)** — When a new ruling on the same Task updates an older ruling. The new ruling requires the user's quote and preserves the causal link between old and new. Each new ruling can supersede at most one older ruling because Mashu cannot verify the semantic link, capping how many rulings one quote can close.

**`task_get` returns every active ruling with the user's quote.** Because active rulings are capped in count, nothing is truncated. Quotes are always displayed alongside the restated ruling because a restatement can overgeneralize what the user actually said, and comparing against the quote is the reader's safeguard against scope creep. `task_search` also searches rulings with their quotes, returning active ones first alongside `status` and `settled_in` or `superseded_by` so decisions made in closed or sibling Tasks and where they landed remain findable. Because short Japanese terms score near 0 in `pg_trgm`, matching checks whether all query terms appear.

**Historical attempts and decisions stay stored as records.** Rows are never deleted (protected by append-only triggers) and remain readable in `mashu task show`, the browser GUI, and the desktop app's Work view as pre-ruling records. MCP does not return them, and `task_get` reports only their counts and how to view them under `past_record`. Calling `task_checkpoint` with `attempts` or `decisions` returns a rejection pointing each to its proper home (`approach`, project docs and `artifacts`, or `rulings`), rather than silently dropping what the caller tried to record.

### 5.5 Artifact Reference

An Artifact Reference points to the original material outside Mashu.

```text
task_id / kind / locator / label / created_at
```

`kind` is one of `git_commit`, `git_branch`, `file`, `document`, `obsidian`, `issue`, `dataset`, `log`, `url`, or `other`. Contents are never stored. Agents append them via `artifacts` in `task_checkpoint`. References attach to the Task, and which write added them is recorded in the `task_state_replaced` event (Section 5.6).

### 5.6 Checkpoint

Agents update an existing Task's Current State via `task_checkpoint`. Record state when finishing or pausing work, changes to `goal`, `approach`, or `blockers`, user rulings and withdrawals, and external artifact locations. Put experiment outputs, measurements, rejected options, and step-by-step progress in commits and project documentation.

Supplied fields replace prior values, omitted fields keep prior values, and empty strings or empty lists clear fields. Passing `name` renames the Task after duplicate checking.

In principle, call `task_checkpoint` once per session per Task before leaving the work. To avoid cluttering append-only history with mid-discussion drafts, record only user decisions not yet captured in code or docs. Implemented decisions point to their commit instead.

Because the user may make another decision after a checkpoint, subsequent calls in the same session are neither blocked nor warned. To measure checkpoint frequency, write events record a per-MCP-server-process ID as `session`.

Record rulings and supersessions via `rulings` (with `supersedes` when needed), settlements via `settle_rulings`, withdrawals via `withdraw_rulings`, and external outputs via `artifacts`.

Current State replacement and history appends execute in a single transaction. Before writing, Mashu validates lengths, item counts, input content, kinds, ending targets, optimistic concurrency, and budgets, returning all shape and limit errors together across all rows and fields. If any check fails, nothing is written.

Per-call snapshots were rarely read and duplicated commit logs. Instead, `task_state_replaced` events record an optional `what_changed` note plus the IDs of rulings, withdrawals, and artifacts written alongside it.

State snapshots are written only on close (Section 6). Closing writes one checkpoint row holding the closing Current State and `what_changed` containing the close outcome and reason.

```text
what_changed / Current State at save time / evidence (artifact refs, historical non-close rows only) / created_at / created_by
```

Checkpoints are append-only history and never appear in bootstrap. Historical rows remain readable via the `checkpoints` expansion on `task_get` and in the Work view. Calling `task_checkpoint` never closes a Task.

### 5.7 Do not persist summaries

Generate session summaries, daily logs, and status reports on demand from Current State, Rulings, and Artifact References. Mashu does not store generated summaries to avoid duplicate drift.

## 6. Closing a Task

Agents never guess when a Task is finished. Even if an agent thinks implementation is complete, it cannot set status to `closed`: the user may still have manual steps, may want to inspect the output, or the agent may misread completion criteria or finish only its slice of the work.

```text
mashu task close                     Decision screen listing open Tasks (one key per item, one confirmation for batch proposals)
mashu task close <id>... --outcome   outcome: completed / abandoned / superseded
```

Closing pins a final checkpoint snapshot and removes the Task from bootstrap. This is the only time a state snapshot row is written, storing the closing Current State and `what_changed` formatted as `closed as <outcome>: <reason>` (Section 5.6). Reasons are capped at 500 characters just like proposals. If the prefix pushes `what_changed` past 500 characters, only the copy in `what_changed` is truncated while the full reason stays in `task.close_reason` and the `task_closed` event detail. Reopening clears `close_reason` while preserving the full event. Rulings, artifacts, and historical rows are preserved. Reopening a closed Task is user-only via `mashu task reopen <id>`.

### 6.1 Close Proposal

Only the user decides to close a Task, while agents may propose closing. When reviewing 18 Tasks at once, the user should not have to retype 18 Task IDs and outcomes by hand.

`task_propose_close` requires both `outcome` and `reason`. Proposing does not change `open`/`closed` status and does not extend the Activity Lease. If the user closes with the same outcome and leaves reason empty, the proposal's reason is copied to `close_reason`. If the user picks a different outcome, the proposal's reason is not reused.

The proposal captures `task_state.updated_at` at proposal time. If state changes afterward, Mashu marks it as a stale proposal and asks re-confirmation on acceptance.

Pressing `y` on the close decision screen closes all Tasks whose proposals have not been overtaken by newer state updates. It displays the count, each Task ID, name, and outcome, and asks for a single confirmation. Each Task re-verifies proposal and state inside its transaction just like single acceptance. If one fails midway, processing stops while already-closed Tasks remain closed. Stale proposals must be decided individually.

## 7. Activity Lease

To stop stale state from being delivered indefinitely when the user forgets to close a Task, every Task has an Activity Lease. Expired Tasks stop being delivered while leaving closure to the user.

Open Tasks store `last_activity_at` and `active_until`. `task_checkpoint`, user state edits, and `task touch` extend the lease. Pausing in the desktop app (`task.pause`) sets `active_until` in the past to make the Task dormant immediately.

The default lease is 14 days. Because compute queues or peer reviews can span several weeks, lease suitability is evaluated from reactivation frequency (Section 15).

Mashu determines whether a Task is `active` or `dormant` from its lease.

```text
active  = open AND now() <= active_until
dormant = open AND now() >  active_until
```

Because evaluation happens when building bootstrap and Task lists, no background worker is needed to flip states. Running `task touch` extends the lease and reactivates the Task.

Dormant Tasks are omitted from bootstrap while keeping their history searchable and resumable. Current State prints `Last known state as of YYYY-MM-DD` with its last verified date (Section 3.1).

For example, if the user forgets to close a Task after fixing a README, delivery stops automatically after 14 days by default, while the Task stays open and searchable later.

## 8. Bootstrap and unified token budgets

`session_bootstrap` assembles the context for each session in a fixed order.

```text
1. Memory: always
2. Memory: current Project
3. Topic headings (name, rule count, trigger. Read body via memory_list(topic=...))
4. Active Task bootstrap cards (with full Task ID and last verified timestamp)
5. Temporary Context
6. Pending nomination count
```

Full `approach`, `open_questions`, `blockers`, `next_actions`, Rulings, Checkpoints, Ledger entries, and dormant or closed Tasks are omitted. Cards show only the count of active rulings under details.

Task cards act as an index for selecting which Task to resume. They show Task name, `goal`, `status_text`, and `phase` (when set), plus counts for `approach`, `open_questions`, `blockers`, and `next_actions`. Each card carries the full `task_id` to pass to `task_get`, and bootstrap explicitly instructs agents to fetch full detail before starting work.

Default delivery budgets are shown below. Change them under Settings > Delivery > Delivery limits, stored in the `setting` table (see [Capacity](usage.md#capacity)). Environment variables override defaults only.

`always` cannot exceed Memory, Memory/Task cards/Temporary cannot exceed `TOTAL`, and a single card cannot exceed either Task cards or Task detail. Configurations whose sum of Memory, Task cards, name-only overflow (`card_overflow_capacity`), and Temporary exceeds `TOTAL` cannot be saved. Bootstrap never silently trims sections to fit `TOTAL`.

```text
TOTAL            4000 tokens
  Memory         2000 (always up to 800. Each Project plus always up to 2000, including topic headings)
  Topic body      800 / topic (not pushed)
  Task cards      800 / session (200 / Task. Ordered newest first, overflow names only up to 200)
  Task detail     800 / Task (not pushed)
  Temporary       400
```

Memory and Task card budgets are independent, and unused room in one never carries over to the other. Memory capacity is enforced at admission, whereas total Task card budget is enforced at delivery time (Section 5.3). `mashu status` displays usage and limit for the Project with the heaviest active card total.

For Memory, an agent that does not know an undelivered rule exists will never search for it. For Tasks, cards expose Task IDs up front so the agent fetches full detail via `task_get` only for the Task it is resuming.

Guards ([Memory Specification](memory.md#52-guard-topic-action), Section 5.2, topics bound to actions) are a delivery mechanism for Memory and are not used for Project State.

## 9. Write discipline

Agents choose the MCP tool according to what happened.

```text
An incident occurred                   → pain_report
The user asked to remember something   → memory_admit
Handing off to the next session        → task_checkpoint
```

In `task_checkpoint`, `rulings` records only decisions made by the user about that work, accompanied by the user's words. Never include agent judgments or investigation notes.

Preventing a recurrence may require a standing rule or a one-time fix.

```text
Needs an ongoing rule     → prevention_kind=rule (default). Creates a candidate for user review
Fixed in a single action  → prevention_kind=work. Creates no candidate, appends to Task next_actions
```

Both cases write a row to `ledger` so incidents can be counted. Because review judges whether to adopt a rule (accept, reject, or postpone), none of which executes a fix, `prevention_kind=work` never creates a candidate and remains available for similarity matching against later incidents.

To allow reporting an incident before a Task exists, `work` is accepted without `task_id`. Mashu reports that it was not filed on a Task and leaves `ledger.filed_task` as `NULL` so unfiled work incidents can be counted.

If an agent forgets to record a checkpoint, the next session checks the last verified date and verifies against primary sources (Section 3.1). Instructions and hooks (such as Stop hook reminders) encourage checkpointing without enforcing it.

The table lists who can write each kind of record.

<details>
<summary>Actions available to agents and to the user</summary>

| Writable item | Agent | User |
|---|---|---|
| Incident / nomination | Yes | Yes |
| Task creation, state, checkpoint, artifact | Yes | Yes |
| Recording, superseding, and withdrawing rulings | Only when quoting the user's words | Add, supersede, or withdraw from the desktop app |
| Settling rulings (`settle_rulings`) | Only when supplying a source reference (`settled_in`) | Settle from the desktop app |
| Task close / reopen | No | Yes |
| Close proposal (proposal only, not a decision) | Yes | Yes (withdraw) |
| Memory admission, retire, replace, restore, redeliver | Execute under explicit instruction, or pending proposal | Direct action |
| Memory revise | No | Yes |
| Temporary Context | No | Yes |
| Project / Route | No | Yes |
| Topic | Only when created alongside an explicitly instructed admission or delivery change | Yes (also created when applying a `redeliver` or `replace` proposal) |

</details>

## 10. Rejecting input containing PII

The same check used by Memory (`redact.py`, sharing the banned-patterns file with the commit hook, see [Memory Specification](memory.md), Section 4) runs on every Project State write: real names, affiliations, student IDs, secrets, tokens, and absolute paths containing home directories. If the pattern file cannot be read, Mashu allows the write while flagging `unchecked` rather than reporting a pass. Because an artifact's `locator` is a reference, home directory prefixes are normalized to `~` before checking just as in Memory references.

## 11. Automation is strictly deterministic

Mashu has no LLM background workers and no autonomous Memory admission or retirement driven by usage counts, elapsed days, or confidence scores. Automated state changes are limited to explicitly instructed operations, expiry of registered Temporary Context, and retiring an old Memory as part of an approved replacement. All other automation is strictly deterministic: lease derivation, token counting, hard limits, duplicate matching, and orphan reference checks. Mashu never asks an LLM to judge whether a Task looks finished.

## 12. Interfaces

### 12.1 MCP tools

Memory tools are listed in [Memory Specification](memory.md#71-memory-mcp-tools), Section 7.1. `session_bootstrap` also returns Task cards (Section 8), and `pain_report` accepts `prevention_kind` (`rule` default or `work`) and `task_id` to support the two forms in Section 9.

| Tool | Purpose |
|---|---|
| `task_create` | Create a Task with duplicate checking (Section 5.2) |
| `task_get` / `task_search` / `project_list` | Explicit lookup and search |
| `task_checkpoint` | The only tool an agent uses to update state. Replaces Current State (including `phase`) and optionally renames the Task (with optimistic concurrency, duplicate check, hard limits, and budget check), plus recording, superseding, settling, or withdrawing rulings and appending artifacts. Does not save a state snapshot row (Section 5.6) |
| `task_propose_close` / `task_withdraw_close_proposal` | Propose or withdraw closing a Task (Section 6.1) |

Active rulings are always returned by `task_get`, while artifacts and close checkpoints are requested via expansion parameters on `task_get` to avoid tool proliferation. Only `task_get` returns full state, while other Task tools return card view and budgets (Section 5.3). **`task_close` is never exposed to agents over MCP.** Because proposing does not close a Task, `task_propose_close` does not violate this rule.

### 12.2 CLI

<details>
<summary>Task-related CLI commands</summary>

```text
mashu                           Human dashboard opening Attention / Memories / Work / Settings
mashu gui                       Read-only browser view including Tasks (docs/memory.md, Section 7.2)
mashu desktop-backend           Child process for the desktop app. Runs Task and Project actions through the same functions as Work and close screens, and Session preview writes no delivery record (docs/memory.md, Section 7.2)
mashu task list [--dormant] [--closed]
mashu task show <id>            Full state, history, and artifacts
mashu task create / touch <id>
mashu task close                Decision screen (no arguments)
mashu task close <id>... [--outcome ...] / reopen <id>

mashu pain --prevention-kind {rule,work} [--task <id>]   Both forms from Section 9
```

</details>

The dashboard has four areas (Attention, Memories, Work, Settings & health) and refreshes counts each time you return from a sub-screen. Attention covers reviews, close proposals, and dormant Tasks. Work browses and searches active, dormant, and closed Tasks and Projects, displaying Current State, proposals, full history, and artifacts. In addition to creating, touching, closing, and reopening Tasks (and pausing in the desktop app), the user can edit open Task names, assigned Projects, Current State, and Project names. Edit inputs open pre-filled with the current value for incremental edits rather than full retyping. This path corrects current state only and never edits rulings, checkpoints, artifacts, or past records. Settings & health covers status, bootstrap preview for the current cwd, creating/editing/removing Projects and routes, Delivery limits, toggling Agent approval, and migrations.

Pressing `c` in Work opens the same close decision screen scoped to the selected Task. The dedicated close list, Work, and CLI `task close <id> --outcome ...` keep explicit outcomes and proposal acceptance as separate actions. Proposal acceptance re-verifies the displayed proposal and state inside a transaction. Stale confirmation runs only when accepting a proposal, and pressing Ctrl+C while entering a reason aborts without changes.

**Uramashu (裏摩周)** is an optional tool for viewing open Tasks by Project and last updated date. Each dot marks a Task's last update. Select a Project to see its open Tasks, or a date cell to see only those last updated on that day.

Its source lives in the same repository, while the runnable archive is excluded from the core wheel, desktop app, and auto-updater and distributed separately as `uramashu.pyz` on GitHub Releases.

**In the desktop app**, Install under Settings > General fetches `uramashu.pyz` matching the running Mashu version (including beta releases) from `https://github.com/<owner>/<repo>/releases/download/v<version>/uramashu.pyz`, using the GitHub `origin` repository if present or the official repository otherwise, just like `tools/update.sh`. Other requests wait while downloading, capped at 8 MiB and roughly 30 seconds. Choose **From a file…** to load a local `.pyz`.

Through either path, Mashu compares `__main__.py` inside the archive (up to 256 KiB) against `uramashu/__main__.py` in the running checkout after normalizing line endings to LF. Only on an exact byte match is the file atomically saved to `~/.config/mashu/addons/uramashu.py`. Any mismatch or download failure leaves an existing installation untouched. Uninstall deletes only that file, leaving the database and any local `.pyz` untouched.

While installed and matching the checkout, Uramashu appears in the left navigation between Work and Settings. Installing and uninstalling take effect without restarting. Startup checks do not connect to the database, and unsupported backends omit it from navigation. When an update causes a version mismatch, reinstall from Settings.

In the desktop app, Uramashu fills the area to the right of navigation. Active and Paused toggles plus search filter the visible Tasks. To the right of each Project sit an Older column and cells for the last 15 days, with dot color and shape indicating `phase`. Each Project shows the total number of blockers (red stop sign) and open questions (ochre speech bubble) for the Tasks that match the current filters. Zero counts are left blank. When window width is 860 px or narrower, cells wrap below the Project name.

All rows start collapsed. Selecting a Project name expands all open Tasks for that Project, and selecting a cell expands only the matching Tasks directly below that row, sorted by last updated descending. Opening another row closes the previous one. Selecting the same target again or pressing Esc collapses details. Open in Work jumps straight to that Task.

`uramashu.tasks` reads `tasks.task_list(cur, activity="open")` and formats results with the installed `_task` helper. On every call, it re-verifies the saved code against the checkout and executes only the verified bytes. Task data is never written to disk.

**Standalone use** runs `uv run python /path/to/uramashu.pyz` inside a Mashu checkout. It reads via `db.read_only` and generates a self-contained HTML file opened in the browser (`--out`, `--no-open`), rebuilding from current state on each run. Because the HTML contains private Task text verbatim, it defaults to `~/.cache/mashu/uramashu.html` with owner-only permissions on POSIX.

Short-ID resolution shares the same rules as Memory (first 8 displayed characters, rejecting prefixes under 4 characters or ambiguous prefixes with candidates listed).

### 12.3 Delivery

Two-stage delivery for `session_bootstrap` (SessionStart hook plus the two-line shim for hookless clients) is specified in [Memory Specification](memory.md#51-session_bootstrap), Section 5.1. Task write discipline (the three rules in Section 9 and verifying stale state) is delivered via MCP server instructions.

## 13. Schema

28 tables in total: 13 for Memory, 12 for Project State, and 3 shared tables.

```text
Memory:        project route ledger trace memory memory_project memory_revision topic
               nomination memory_change temporary_context temporary_context_project event_log

Project State: task task_state task_checkpoint task_close_proposal
               ruling ruling_withdrawal ruling_settlement ruling_supersession artifact_reference
               attempt decision decision_supersession (historical, no longer written)

Shared:        setting (user-customized limits) schema_migration (applied migrations)
               oauth_code_used (hashes of exchanged OAuth authorization codes)
```

`task_state.phase` is a nullable column with no default, constrained by a `CHECK` to the six values in Section 5.3 (migration 0030).

`ledger` holds `prevention_kind` and `filed_task` (Section 9), linked by a `CHECK` constraint (`filed_task IS NOT NULL` requires `prevention_kind = 'work'`). Because `ledger` is append-only, **the destination must be decided before writing the row and cannot be patched afterward**. Having no way to repair an inconsistent row later is why this lives in a database constraint rather than convention. For `ignored_task_id`, `ignored_decision_id`, and `ignored_source` (locations of unused existing knowledge, Section 15), a `CHECK` rejects rows naming only a decision without a Task. `ignored_decision_id` remains a CLI-only argument for historical decisions and is not accepted by MCP `pain_report`. `CHECK` constraints reject whitespace-only text in `memory`, `memory_revision`, `nomination`, and `temporary_context`.

All tables live in `public` without PostgreSQL schema separation (`memory.*` / `project.*`). **Boundaries live at the code module level** (`projects.py`, `tasks.py`, and `task_history.py` hold Project State logic without mixing into Memory modules). The only extension is `pg_trgm`, with no `pgvector`.

Concurrent writes serialize with advisory locks just like Memory: between duplicate matching and creation in `task_create`, during `task_checkpoint` (state replacement plus history appends), and during `close` (snapshot plus closing). Because leases have no stored state transition (Section 7), no lease transition lock is needed.

## 14. Invariants

Enforced by database and service-layer tests.

<details>
<summary>Invariants verified by tests</summary>

```text
Task lifecycle:
  Rulings cannot be recorded, superseded, or withdrawn without the user's words, settling requires a source reference, and each ruling ends at most once
  task_get returns all active rulings with the user's words, and never returns ended rulings or historical attempts and decisions
  Agents cannot close a Task
  An agent's close proposal never changes Task status
  Silence never closes a Task (leases only derive dormant)
  Dormant state is never delivered as current truth
  Task cards are never delivered without a last verified date
  Full Current State is never delivered in cards alone, requiring task_get before starting work

Memory:
  Agent-initiated Memory changes remain pending proposals
  Explicitly instructed executions record actor and approval provenance separately
  MCP approval provenance is an audit trail and does not authenticate conversation truth
  Every active Memory has evidence
  Retiring requires a reason and retirement_kind, handling conflicts by kind
  Changes to proposal version, target revision, or conflicts block applying stale decisions

Bootstrap:
  Only active Memory and active Task cards are pushed
  Only topic headings are pushed, never topic bodies, and heading tokens count toward Memory capacity
  Dormant Tasks, closed Tasks, and history are never pushed
  Total tokens never exceed the hard cap
```

</details>

## 15. Evaluation metrics

`event_log` supports measuring at least the following: active and dormant Task counts, automatic dormancy rate, reactivation frequency, token usage of Task cards and full detail, `task_card_write_refused` counts and overage amounts, counts of `ruling_recorded`, `ruling_settled`, `ruling_superseded`, `ruling_withdrawn`, and `ruling_cap_refused`, checkpoint rate, stale-state incidents (`pain_report` where trusting outdated state caused wrong work), and unused-knowledge incidents (`pain_report` where wrong work happened despite existing knowledge in a Task's state/rulings or an instruction file/skill, counted as `knowledge_unused` when `ignored_task_id` or `ignored_source` is supplied).

<details>
<summary>Observations and interpretations (15 items)</summary>

| Observation | Meaning |
|---|---|
| Task cards grow long | `goal` and `status_text` are turning into a journal instead of an index. Recalibrate the card limit |
| Frequent `task_card_write_refused` | Card limit is too tight for real usage, or detail is leaking into `goal` and `status_text`. Inspect the breakdown to see which field causes overages |
| Full detail grows long | Schema is too broad or primary sources are being copied into Tasks. Revisit field count and limits |
| Active Tasks keep growing | Lease is too long or the definition of activity is too broad |
| Frequent reactivations from dormant | Lease is too short for the cadence of research or review cycles |
| The user rarely closes Tasks | Not a failure as long as dormancy works. Do not treat closure as mandatory for lifecycle health |
| Ruling slots fill up in days, frequent `ruling_cap_refused` | The user-quote gate is failing to filter. Check whether agents are turning minor instructions into rulings |
| User corrects ruling wording as "I never said that" | Agents are overgeneralizing narrow approvals, and side-by-side quotes are not catching it |
| Repeatedly re-proposing already tried or decided options | Moving attempts and agent decisions out of Mashu went too far, or project docs and logs are not being consulted |
| Project docs bloat at the same pace with the same noise | The problem is writer incentives, not storage location |
| Agents fail to record state | Improve instructions or hooks. Missing a record is safer than auto-generating wrong state |
| Stale-state incidents occur | Dated cards and source verification discipline (Section 3.1) are not holding. Revisit delivery format |
| Unused-knowledge incidents occur | Knowledge existed in a reachable place yet failed to take effect at decision time. For Tasks, question ruling wording or discoverability across Tasks. For instruction files, question wording or delivery. Adding a Memory rule saying "read that file" will not fix it |
| Memory nominations flood in | Check whether Project State facts are being promoted casually into Memory |
| Effort spent rediscovering state on resume does not drop | Question Project State itself: the premise in Section 1 has been refuted |

</details>

The target is for a new session to pick a Task from its card and resume work after a single `task_get`, preventing re-proposals of settled user decisions, bloated work logs, and stale cards while ensuring work state never crowds out Memory capacity.

## 16. Non-goals and omitted mechanisms

Mashu is none of the following: full chat-history storage, an AI diary, a replacement for Git, Obsidian, or an issue tracker, a document management system, a vector knowledge base, an autonomous project manager, an automatic completion detector, or a universal semantic memory.

Mashu omits speculative extraction, Session End Extraction, LLM sweepers, `pgvector`, unified Knowledge Entities, delivery of unreviewed knowledge, batch review, automatic rewriting of stale entries, autonomous agent admission or retirement of Memory, and AI-decided Task closure. Explicitly instructed Memory operations always carry the provenance defined in [Memory Specification](memory.md#41-admission), Section 4.1.

## 17. Principles of recording and delivery

Memory admits rules only with verified evidence. Agent-initiated proposals stay pending, and explicitly instructed operations record provenance without authenticating conversation truth.

Current State is updated by agents and delivered as dated cards, with full state fetched explicitly by Task ID. History is not pushed, and external outputs stay in their primary sources.

Only the user closes Tasks. Tasks past their Activity Lease stay open while dropping out of startup delivery.
