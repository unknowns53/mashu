# Mashu Memory Specification

English | [日本語](memory.ja.md)

Memory covers only rules whose omission caused actual harm and rules that the user explicitly instructed Mashu to record.

Mashu does not let agents guess from experience or preferences what might be useful later and save it. Incident reports and explicit user instructions are recorded as the evidence required at admission (Section 2).

For work-state management and overall bootstrap delivery budgets, see the [Project State Specification](project-state.md).

[README](../README.md) | [Project State Specification](project-state.md) | [Setup](setup.md) | [Usage](usage.md) | [Reference](reference.md)

## Contents

- [Concept](#1-concept) / [Definition of evidence](#2-definition-of-evidence) / [Ledger](#3-ledger-undelivered-records)
- [Admission](#41-admission) / [Capacity](#42-capacity) / [Retire](#43-retire) / [Delivery](#5-delivery) / [Temporary Context](#6-temporary-context)
- [MCP tools](#71-memory-mcp-tools) / [CLI](#72-cli) / [Schema](#8-schema-13-memory-tables) / [Evaluating delivery](#10-evaluating-delivery-and-checking-recurrences)

## 1. Concept

To keep the total volume of rules delivered to the next session small, Mashu verifies evidence at admission and caps capacity per delivery scope.

| | How Memory works |
|---|---|
| Evidence for admission | Incident report or explicit user instruction |
| Delivery | Full text of applicable rules. For topics, heading and trigger |
| Capacity | Checked per delivery scope at admission |
| Review | Exception handling (a few items per week) |
| Unreviewed knowledge | Never delivered |

Creating candidates on speculative future usefulness increases the effort spent judging admission, checking duplicates, and retiring stale rules. Because an agent does not know what it does not know, rules left to search go unread when needed. At the same time, letting rules grow unchecked breaks the startup delivery budget. That is why admission is restricted.

The basic idea matches `CLAUDE.md` and `AGENTS.md`: communicating what matters to a new session. Mashu manages rules of that kind in a form shared across multiple CLIs.

General notes and reference materials belong in project documents or Obsidian. Work state is managed as Project State (see [Project State Specification](project-state.md), Section 2).

## 2. Definition of evidence

Mashu accepts two kinds of evidence.

| Evidence | Definition | Condition for becoming a candidate |
|---|---|---|
| **Incident** | Missing or outdated knowledge actually produced wrong work | One occurrence creates a candidate |
| **Explicit instruction** | The user explicitly instructed Mashu to record a rule | Immediate (see Section 4.1 for paths) |

"Might be useful later" alone never creates a candidate.

When evidence comes from an incident, the first occurrence cannot be prevented. A candidate is created on the first report so prevention can be considered without waiting for a recurrence.

## 3. `ledger` (undelivered records)

`ledger` records evidence used to judge whether to adopt a rule, such as incident reports and user instructions. Recording an entry requires no review.

Records are append-only, adding one row per report.

<details>
<summary>Fields of ledger</summary>

| Field | Meaning |
|---|---|
| `kind` | `incident` (wrong work occurred) / `explicit` (explicit user record, written as evidence by the immediate path in Section 4.1) / `claimed` (user instruction quoted by an agent, written as evidence by path 2 in Section 4.1) / `proposed` (replacement wording drafted by an agent for its own replace proposal, not a user instruction) / `friction` (no longer accepted on write, historical rows only) |
| `what` | What went wrong |
| `prevention` | What knowledge would have prevented it. **The text matched during similarity lookup** |
| `project_id` | Project where it occurred |
| `source` | Session reference |
| `violated_memory_id` | Active Memory named by the reporter as delivered yet not followed (optional) |
| `ignored_task_id` | Task named by the reporter as holding the knowledge in its state without being used (optional, regardless of whether it was read) |
| `ignored_decision_id` | Past decision on that Task that already addressed the situation (optional, requires `ignored_task_id`, passed only via CLI `--ignored-decision`) |
| `ignored_source` | Instruction file or skill named by the reporter as holding the knowledge without being used (optional, path relative to `~` or the repository, or `skill <name>`) |
| `created_at` | Recording timestamp |

</details>

`ledger` rows are never delivered to sessions. They are used for similarity matching against future incident reports and as evidence when reviewing candidates.

**Matching uses `pg_trgm`.** No embedding model is used. When `pain_report` (Section 7.1) records an entry, it matches `prevention` against existing `ledger` rows, retired Memory tombstones, and active Memory, and returns the matches.

Checks run in order: explicitly named Memory, retired Memory, active Memory, then pending candidates.

<details>
<summary>Matching order and behavior at each step</summary>

0. **When the reporter names an active Memory in `violated_memory_id`**, Mashu treats it as a delivery failure for that Memory before running similarity matching (as in step 2, it creates no candidate and logs `delivery_failure_suspected`). If the named Memory does not exist or is not active, the call is rejected without writing anything, since a retired rule was not delivered and cannot have been violated. The event detail sets `found_by` to `reported`, distinguishing it from `similarity` in step 2. This is also recorded when `prevention_kind='work'`, while the work item is still appended to the Task as usual.
1. **When matching a retired Memory** (tombstone) at or above the threshold, Mashu returns the retirement reason, kind, and successor or relocation destination. Conflicts with `withdrawn` or `legacy` rules are attached to the candidate without blocking normal incident candidate creation, and admission without reading those reasons is disallowed (Section 4.1). `relocated` appears as a warning without blocking candidate creation. If a `superseded` rule's successor is active with matching content, Mashu treats it as hitting an active Memory and investigates delivery.
2. **When similarity to an active Memory** reaches or exceeds the threshold, adopting the same rule again will not prevent recurrence, so no candidate is created. Mashu writes the report to `ledger` and records `delivery_failure_suspected` in `event_log`. `mashu status` shows the last 30 days' count (Section 10). In Japanese, paraphrasing the same rule can score around 0.05 to 0.1, below the 0.45 threshold. Step 0 exists so reporters can name the violated Memory directly.
3. **When matching a pending candidate** at or above the threshold, Mashu does not create a new candidate and instead **appends the new `ledger` row as evidence on the existing candidate** (Section 4.1).
4. An `incident` alone creates a new candidate.

When the reporter names a Task in `ignored_task_id` or an instruction file or skill in `ignored_source`, and step 2 finds no delivery failure, Mashu stops before steps 3 and 4 and creates no candidate. The knowledge already existed there, so missing knowledge was not the issue. Turning "read that place before acting" into a candidate only asks the agent to stop failing at what it just failed to do and pushes review work onto the user. The `ledger` row is kept, `knowledge_unused` is logged in `event_log`, and `mashu status` displays the last 30 days' count. That count informs how that source is handed off rather than feeding Memory (see [Project State Specification](project-state.md), Section 15). To improve that source's wording or delivery, file it on a Task with `prevention_kind='work'`. Because naming an ignored source never creates a candidate, the rule text length limit is not applied to `prevention`. If the named Task does not exist, or the named decision does not belong to that Task, the call is rejected without writing anything.

Both `violated_memory_id` and `ignored_task_id` accept either a full UUID or the 8-character prefix printed by the SessionStart hook, since hook-delivered sessions do not have full IDs.

</details>

The threshold is calibrated empirically. Automated matching is never final on its own. Similar matches are presented so a human or the reporting agent can verify whether they prevent the same incident.

## 4. Memory

Only rules promoted with evidence enter Memory.

| Field | Meaning |
|---|---|
| `content` | Full text pushed to sessions. Write only the rule in one sentence. Newly written text is capped at `content_limit` (default 120 characters) |
| `project_id` | Owning Project. `NULL` means global (applies to `always` rules and rules in topics without a Project). `always` rules cannot have a `project_id`, enforced by a database `CHECK` constraint. Any candidate Project or prior Project is dropped when writing as `always`. Passing `--project` with `always` in the CLI is rejected. Rules with `delivery = 'project'` also reach any additional Projects listed in `memory_project` |
| `delivery` | `always` / `project` / `topic:<name>` |
| `evidence` | References to one or more supporting `ledger` rows (required). A database trigger verifies that every referenced `ledger` row exists. Because `ledger` is append-only, valid references at write time can never break |
| `status` | `active` / `retired` |
| `retirement_kind` / `retire_reason` | Present only when retired. Reason is required. `retirement_kind` is `withdrawn` / `superseded` / `relocated` / `legacy` |
| `superseded_by` | Successor Memory ID when `superseded` |
| `relocated_to_kind` / `relocated_to_id` | Relocation target when `relocated` |

- Mashu has no generic Entity, Version, or Proposal tables. It uses a wording revision table (`memory_revision`) and `memory_change`, which covers only `retire`, `replace`, `restore`, and `redeliver` of existing Memory.
- **No active Memory can exist without evidence.** For explicit user entries, the explicit record itself serves as evidence.
- Only the user revises `content`, and previous wording remains in `memory_revision`.
- **Each `content` is capped at 120 characters (`char_length`, default, configurable via `content_limit` in Settings).** Put rationale, measurements, dates, and background in `why` (up to 500 characters), stored in `what` of the supporting `ledger` row. If `why` is omitted, `what` uses a standard placeholder. Reasons can later be added or rewritten from the latest reason using Edit in the desktop app. Either way, Mashu appends a new `kind = 'explicit'` `ledger` row (with `prevention` set to the current wording) to `evidence` while preserving earlier reasons. Changing only the reason leaves `content`, delivery, and `updated_at` unchanged. Because `ledger` is append-only, this is the only way to add a forgotten reason. `ledger` rows are readable via `memory_get` and are never pushed. Capacity (Section 4.2) bounds total active Memory rather than individual rule length. Mixing rationale or measurements into rule text makes the rule itself harder to read. The length limit applies only to newly written rule text: `mashu remember` and TUI creation, `memory_admit` and `memory_nominate` wording, editing candidate or Memory wording, rewriting at admission, `pain_report` with `prevention_kind='rule'` (`prevention` becomes candidate text), and converting from Temporary Context (which creates new Memory text). Operations that carry existing text forward without rewriting it—admitting an unedited candidate, restoring, changing delivery, and retiring—are exempt so rules written before a limit was lowered do not have to be rewritten on every unrelated action. Exceeding the limit returns a rejection naming the field, limit, actual length, and where the extra detail belongs (`why` in MCP, `--why` in CLI, `what` in `pain_report`). Whitespace-only text would push blank lines and is rejected on the same path as well as by a database `CHECK` constraint.
- Writes containing personally identifying information (real names, affiliations, student IDs, absolute paths containing home directories) are rejected at entry. The banned-pattern list is read from an external file outside the repository (shared with the commit hook). If the file is missing or unreadable, Mashu allows the write while reporting that the check could not be run rather than reporting a pass.
- As an exception, reference fields (`conversation_ref`, `ref` in evidence, and `locator` in artifacts) rewrite the home directory prefix to `~` before checking. Home paths in reference fields account for most banned-pattern rejections, and references are not authored prose, so normalizing them preserves provenance. Text body fields are rejected without rewriting.
- Rejections report the offending argument name (down to the list index, such as `artifacts[0].locator`), the character position within the string, and the pattern number. Rejections that do not say where to fix the input only make agents rewrite unrelated arguments. The matched substring and pattern itself are never included in rejection messages or logs because the pattern list is private and rejections are recorded.

### 4.1 Admission

Mashu creates candidates (nominations) in two cases.

1. An `incident` reported via `pain_report` (created automatically)
2. An agent quoting a user's instruction from conversation via `memory_admit` with the wording and a short quote of the instruction. The instruction is stored as a `kind = 'claimed'` `ledger` row that serves as evidence. Passing `why` records the rationale in `what` of that row. What happens next depends on Agent approval below.

Whether an agent can add or replace a rule by quoting an explicit user instruction is controlled by the user through Agent approval (`agent_approval` in `setting`), which defaults to off. Change it in the desktop app under Settings, in the TUI under Settings, or with `mashu approval on|off`. Because agents can run CLI commands too, `mashu approval on` succeeds only when stdin and stdout are attached to a terminal and the user types `on` at the prompt. Turning it off requires no confirmation.

The server cannot verify whether the quoted instruction actually occurred or whether an in-conversation correction was meant to become a standing rule. Because MCP instructions alone cannot prevent agents from misreading intent, the user decides which models to trust with immediate approval.

- When off, `memory_admit` creates a candidate without admitting it. In `what` of the `ledger` row, Mashu places the quoted instruction and conversation reference below the rationale so they are visible in review. If the wording matches an existing pending candidate, it appends evidence to that candidate instead. The response tells the agent the candidate is queued and instructs it not to tell the user the rule was saved. Because the user selects delivery and topic during review, any delivery or topic passed by the agent is ignored. Admitting by candidate ID is rejected. `memory_change_instructed` for `replace` creates a proposal without applying it, and `memory_change_apply` refuses to apply `replace` proposals.
- When on, `memory_admit` creates and admits the candidate in one transaction in a single call, and `replace` proposes and applies in one call.

In either mode, `retire`, `restore`, and delivery changes under explicit user instruction take effect immediately when executed by an agent, without requiring separate confirmation in another screen. Provenance records `user_instruction`, the short instruction quote, and the conversation reference, while keeping the agent as the actor. MCP tools do not take approval type as an argument because `user_instruction` is the only approval type an agent can execute, so exposing it as a parameter would only invite errors. This is an audit trail, not authentication: the server cannot verify that the instruction genuinely happened in conversation. An agent's own usefulness judgment, confidence, or absence of objection is not approval. This boundary rests on MCP instructions and operational trust.

Agent-initiated admission passes through `memory_admit` with explicit instruction provenance only when Agent approval is on. `memory_nominate` creates a candidate without admitting it and is used to draft a successor for an agent's own `replace` proposal. Because that wording is not a user instruction, it is stored as a `kind = 'proposed'` `ledger` row and candidate, and never merges into a similar pending candidate (merging would return text different from what the proposal pinned). MCP has no mechanism to prove conversation authenticity. **Admission, retirement, replacement, and restoration initiated by an agent on its own stay as proposals and are never applied without explicit instruction or a server-enforced condition.** Direct CLI and TUI actions record `user_direct` to distinguish them from agent actions.

<details>
<summary>Checking existing candidates, replay handling, and specifying delivery</summary>

When Agent approval is on, a `memory_admit` call given wording stops without admitting if there is information the agent has not yet read. One case is when similarity matching merged into an existing pending candidate whose wording and evidence the agent has not seen. The other is when the candidate has `withdrawn` or `legacy` conflicts whose conflict IDs and an instruction addressing them are absent from the approval provenance. When it stops, Mashu commits only the `ledger` row and candidate and returns the candidate's `version` and conflicts. The agent reads them and calls `memory_admit` again with `nomination_id` and that `version`. That path rejects admission if wording, project, kind, evidence, or conflicts changed after reading. Admission stores the entire initial response under the request ID so retries return the same response even if the Memory was later edited or retired. Stopped responses are also stored under the request ID so replaying the same request ID returns the initial stopped response without duplicating `ledger` rows or candidate evidence.

When Agent approval is on and `memory_admit` specifies `delivery='topic'` with a topic that does not yet exist, pass a one-sentence trigger (`topic_trigger`) and optionally the Project where its heading should appear (omitting lists it in all sessions). The topic is created in the same transaction immediately before admitting the Memory, and is not created if admission stops or fails capacity checks, avoiding empty topics. The topic creation event records the same approval provenance as admission. Omitting `topic_trigger` returns a rejection stating what to pass. Passing a trigger for an existing topic is allowed only when its trigger and Project match the existing topic (for request replay). A new topic's source (Section 5) may be passed via `topic_source`, and is allowed on an existing topic only when it matches the existing source.

In direct actions and review, the user picks delivery. When Agent approval is on and an agent admits, Mashu uses the nomination's Project and default delivery, with any overrides included in the proposal.

</details>

To avoid making the user judge the same rule multiple times, Mashu matches against pending candidates before creating a new one. If similarity meets or exceeds the threshold, the new `ledger` row is added as evidence on the existing candidate. Because recurrence count informs review, every individual report is kept.

When new evidence is added to a postponed (`deferred_at`) candidate, Mashu clears its postponed state and brings it back into the active list because recurrence changes the basis for judgment. The previous postponement reason (`defer_reason`) stays recorded so earlier reasoning remains visible.

**Conflicts with retired Memory are checked on every admission path.** `withdrawn` and `legacy` rules are surfaced as conflicts with their reasons, requiring an explicit instruction acknowledging them before admission.

<details>
<summary>Handling conflicts with retired rules by operation</summary>

| Path | Behavior |
|---|---|
| `pain_report` (1) | Creates a candidate under normal rules and stores conflicting tombstone IDs in `conflicts`. Matching an active successor is treated as a delivery issue |
| `memory_admit` with wording (2) | Records conflicting tombstones on the candidate and displays them in review. When Agent approval is on, `withdrawn` or `legacy` conflicts block admission without an explicit instruction addressing them, returning the candidate instead. `relocated` and `superseded` appear as warnings in the response |
| `memory_admit` / `memory_change_apply` | Verifies current nomination or proposal version, target, successor wording, Project, evidence, and conflicts, rejecting if anything changed after reading. Stores approval provenance on the event |
| Direct CLI / TUI actions (adding, editing wording, converting from Temporary Context) | Records `user_direct`. For `withdrawn` or `legacy` conflicts, displays the reasons and requires explicit confirmation of the conflicting IDs |

</details>

With or without conflicts, new evidence appears in the candidate list. Whenever a `withdrawn` or `legacy` conflict exists, admission requires an explicit instruction made after reading the retirement reason.

### 4.2 Capacity

Total Memory delivered in bootstrap is capped (`memory_capacity`, default 2000 tokens). Promotions that would exceed the cap are rejected. Retire existing Memory or narrow delivery to `project` or `topic` before retrying.

Because agents have no search tool for undelivered rules, capacity is enforced at admission so everything eligible fits in startup delivery.

Time-bounded conditions are also delivered on every session while active, so they have their own cap.

Separate from Memory's 2000 tokens, Temporary Context has a 400-token budget (see [Project State Specification](project-state.md), Section 8). Keeping the caps separate prevents conditions lasting up to two weeks from blocking permanent rules. Total bootstrap delivery stays within 4000 tokens.

Because `always` rules reach every Project, Mashu caps `always` separately (`always_capacity`, default 800 tokens) inside the overall Memory budget to leave room for Project-specific rules.

A rule delivered to multiple Projects counts toward each Project's budget. Revising wording, restoring, and adding target Projects check capacity across every affected Project.

Because rule lengths vary, capacity is measured in tokens.

When `always` is full, rules needed only in specific Projects can be narrowed (`mashu deliver <id> project --project <name>`).

Rejection messages report the room available before the attempted write. When adding to `always` is rejected, the message also shows how much `always` budget moving to a topic would consume: the incremental heading cost for each existing global topic (only the rule-count change for a non-empty topic, or the full heading line for an empty topic) and how to estimate one heading line for a new topic. When adding to a topic is rejected because of its heading line, the message prints the full heading line and its token count, because an empty topic emits no heading until its first rule puts the whole line onto the budget. Suggested remedies match the caller's interface: `mashu` CLI commands for CLI callers, and MCP tool names such as `memory_change_propose` (retire) or `memory_redeliver` for MCP callers.

**Topic heading lines (Section 5) also count as pushed volume.** Headings for topics without a Project reach every session and count toward `always`. Headings for topics with a Project count toward that Project. A heading counts only while the topic has at least one active rule. Topic bodies are not in bootstrap and do not count toward startup capacity, though because a topic is delivered all at once when read, each topic has its own cap (`topic_capacity`, default 800 tokens). Moving rules that matter only during specific tasks from `always` or `project` into a topic frees startup capacity (`mashu deliver <id> topic --topic <name>`).

### 4.3 Retire

- A retirement reason is required, without prompting for re-entry. Status remains `active` or `retired`, while `retirement_kind` records how it was retired.

| `retirement_kind` | Path that records it | When similar content reappears |
|---|---|---|
| `withdrawn` | A person retired it with a reason (wrong, or premise/scope no longer applies) | Shown as a conflict with its reason, requiring an explicit instruction addressing it to re-admit |
| `superseded` | `replace` admitted a successor Memory | Shows the successor ID to check for duplication or contradiction |
| `relocated` | Converted to Temporary Context, or a proposal pointing to that relocation | Shows destination kind and ID without blocking candidate creation |
| `legacy` | Unclassified older data | Shown as a conflict with the old reason. Never auto-classified from free text |

- Users do not choose a retirement kind manually. Separating "was wrong" from "no longer needed" would force a choice on every retirement about whether to block re-entry, which is hard to judge reliably. Every human retirement uses the same path that shows the reason and asks confirmation so agents cannot quietly re-add retired rules. `superseded` and `relocated` exist to carry links to successors or destinations and are recorded only by the operations that create them.
- `superseded` stores the successor Memory ID, and `relocated` stores the destination kind and ID. Self-references, cycles, and nonexistent targets are rejected.
- Neither bootstrap nor similarity matching returns the wording of retired Memory. Explicit `memory_get` and management screens return wording, revisions, evidence, retired status, reason, and successor or relocation target together.
- Restoring passes the usual wording, capacity, duplicate, and conflict checks. Restoring a `withdrawn` or `legacy` Memory records an explicit instruction and reason overriding the retirement while keeping past retirement events. Users can restore directly via `mashu restore`, `o` in the TUI retired list, or Restore in the desktop app. The entered reason serves as the override reason, and `user_direct` is recorded on the restore event.
- `replace` admits the successor and retires the old Memory in one transaction. Capacity is checked against the post-change active set, preserving the original active set on failure.
- Converting to Temporary Context records `relocated` and the destination. Converting back acts only on that relocated entry and never overwrites unrelated `withdrawn` or `legacy` reasons. If the wording hits such conflicts, it shows their reasons and asks for ID confirmation like any other direct write.
- Retiring from the CLI, TUI, or desktop app takes only a reason and records `withdrawn`. `legacy` exists only for historical rows and is never used for new retirements.
- Agent proposal details display target wording, kind, entered reason, evidence, successor, and conflicts side by side. The user's apply action itself serves as `user_direct` approval without adding a second confirmation prompt.
- Mashu has no review due dates or stale-item lists. When total active Memory stays within budget, the user sees bootstrap contents routinely and notices outdated rules directly. If total active Memory grows too large to review by eye, the budget is set too high.

## 5. Delivery

At session start, Mashu delivers rule bodies or topic headings according to delivery scope. There is no agent-facing search. Users can search all Memory from the CLI or TUI. Topics bound to an action also display their rules right before matching operations (Section 5.2).

| `delivery` | Who receives it | When | Problem it addresses | Example |
|---|---|---|---|---|
| `always` | Every session | Session start (bootstrap) | Rules whose omission causes harm in any task | Never claim completion without verification evidence |
| `project` | Sessions whose route matches any selected Project | Session start (bootstrap) | Unrelated domain rules diluting `always` rules | Connection rules for a specific compute cluster, pitfalls of a specific tool |
| `topic:<name>` | Headings in sessions matching the topic's Project (or all sessions if none). Body in sessions entering that work | Headings at start (bootstrap). Body when starting that work (`memory_list(topic=...)`) | Rules needed only for specialized work consuming startup budget in most sessions | Difficulty calibration rules for one project, audio processing pitfalls |

`project` selects the target directory, and `topic` selects the target kind of work. Bind an `action` to a topic when rules must appear right before a specific operation.

- Placing Project-specific rules in `always` inflates delivery for sessions that do not need them.
- Rules read at session start can be forgotten dozens of turns later. A guard re-presents them immediately before the matching operation.
- Even inside one Project, different tasks require different rules. Placing task-specific rules in a topic pushes only one line (name, rule count, trigger) at startup.

**A `project` rule can be delivered to multiple Projects.** When a rule applies across several repositories without belonging in `always`, keep a single Memory and select its target Projects. Duplicating per Project multiplies budget usage and forces separate revisions and retirements. Each rule has one owning Project (`memory.project_id`) and any extra targets in `memory_project`. Candidates, proposals, and `ledger` rows record only the owning Project. Extra target Projects are managed through direct user actions (repeating `--project` on `mashu deliver` or `mashu remember`, the TUI, or the desktop app). Removing the owning Project promotes the first remaining Project to owner. Moving delivery to `always` or `topic`, or moving ownership to another Project, clears extra targets via a database trigger. Revising wording, replacing, or restoring while keeping the owning Project preserves extra targets. `memory_list(project=...)` returns all rules reaching that Project.

Guards respect the topic's Project. When a topic with an action belongs to a Project, it fires only in sessions for that Project.

Topics deliver headings and triggers at startup so the agent fetches the body when starting that work. As with Task cards, declaring fetchable items upfront removes the need for agents to guess search queries (see [Project State Specification](project-state.md), Section 8). When an agent fails to recognize a trigger and leaves a topic unread, Section 10 tracks it.

**A topic can hold a `source` pointing to its original document.** Long human-written prose lives in an Obsidian vault, while Mashu delivers short rules, shows topic rules before actions, blocks invalid writes via hooks, hands off Tasks, and points to external sources. A rule saying "open the original Obsidian note before discussing X" does not say where that note lives. `source` is a path relative to the vault root or repository root, optionally ending in `#heading`. Absolute paths, paths starting with `~`, and paths escaping with `..` are rejected, and `source` passes the same banned-pattern check as rule text. Because the absolute vault path can contain identifying usernames, it is never saved in the database and lives only in `MASHU_VAULT_ROOT`. When set, if the first path component of `source` exists directly under the vault, Mashu treats `source` as a vault note and `memory_list(topic=...)` returns the absolute `source_path` (without `#...`) and boolean `source_exists`. This runs `stat` only without reading note contents. Contents are read only when an agent calls `knowledge_read`, from the configured knowledge store (the local vault or the Google Drive folder in `MASHU_DRIVE_FOLDER_ID`), and are never copied into the database. Checking the first component avoids mistaking repository-relative sources for missing vault notes. When an action-bound topic fires, a single `Source: ...` line follows the rules (Section 5.2). Bootstrap headings omit `source` because headings are pushed every session while sources are needed only when entering that work.

### 5.1 session_bootstrap

Call `session_bootstrap` once at session start. MCP server instructions prioritize high-frequency guidance such as calling `pain_report` on incidents and `memory_admit` on user record instructions. Instructions are capped at 2 KB to match Claude Code and verified by tests. Argument details (such as `version`, approval provenance, and `successor_settings`) live in each tool's description.

The MCP specification does not guarantee that clients present server instructions to the model. Claude Code truncates anything past 2 KB, and Codex does not always apply instructions reliably.

Skipping `pain_report` lowers incident detection. Skipping `session_bootstrap` leaves rules undelivered while the agent has no way to see what was missed.

Mashu uses a hook and a fallback instruction to deliver rules at startup.

1. The SessionStart hook (`startup`, `resume`, `compact`) delivers `mashu bootstrap` output. During `compact`, `session_id` stays unchanged while startup content and rules read mid-session can be dropped from the summary. The hook extracts topics read via `memory_list` and topics presented by guards from the transcript and re-delivers them via `mashu bootstrap --topic`. Extraction looks only at tool calls and hook outputs, ignoring mentions inside conversation text or summaries. If running with `--topic` fails, the hook falls back to re-delivering startup contents alone.
2. In case the hook did not run, instruction files include this reminder. "In sessions connected to Mashu MCP, call `session_bootstrap` once at startup. Skip if the SessionStart hook has already delivered it."

If the hook fails, it exits silently so the agent falls back to calling `session_bootstrap` per the instruction file. Incident reporting and candidate guidance remain in MCP server instructions.

<details>
<summary>Delivery scope when migrations are pending</summary>

When migrations are pending, bootstrap reports them and delivers what it can read from the existing tables and columns.

- On databases older than migration 0025, Project table and column names differ, so bootstrap returns only the pending-migration notice.
- If `memory_project` does not exist yet, rules are delivered only to their owning Project.
- If the topic table does not exist, headings are empty. If only the `action` column is missing, headings are delivered and `guard` returns nothing.

</details>

The bootstrap response contains the following information.

- `delivery = 'always'` Memory (full text)
- Memory reaching the current Project (full text), including rules owned by another Project that also target the current Project. Project is determined from `route` (cwd mapping) or an explicit argument
- Headings of topics visible to the session (name, rule count, trigger): global topics and current-Project topics that have at least one active rule. Bodies are omitted
- Active Task cards (see [Project State Specification](project-state.md), Section 8, each including its last verified timestamp. Dormant and closed Tasks are excluded)
- Active Temporary Context
- Pending candidate count (one-line notice if at least 1)
- After compaction only, full rules of topics the session read or had shown by a guard before compaction (including name, action, and source), skipping topics outside visible Projects, archived topics, and topics without active rules

Nothing else is delivered.

### 5.2 guard (topic action)

A guard is a topic with an `action` set. Because it scopes rules by kind of work just like any other topic, it shares delivery, headings, and listing with regular topics.

- A topic may hold one action (such as `delegate`). The PreToolUse hook maps tool calls to actions (`Agent`, `Task`, and `SendMessage` map to built-in `delegate`, while others come from per-install config), runs `mashu guard <action>` to fetch active rules for the topic bound to that action, and attaches them as `additionalContext` on the call. It does not block the call, because halting every delegation costs more than the harm the rules prevent. The output names the topic and appends a `Source: ...` line after the rules if the topic has a `source` (Section 5). Because the hook prints each row's text from `mashu guard --json` on its own line, the source is returned as a final line with no memory ID.
- At most one open topic may bind to any given action, enforced by a partial unique index in the database. In the desktop app, action can be set when creating or editing a topic.
- Action-bound topics still appear as headings in bootstrap just like other topics. Reading them upon entering work remains available, with the guard layered on top.
- A guard fires once per action per session (and once again after each compaction). If post-compaction re-delivery (Section 5.1) already delivered that action's topic rules, the guard does not fire again in that compaction generation so the same rules are not shown twice. Each firing is logged in `event_log` with the topic ID.
- `guard_followed` events exist only as historical rows written by an earlier blocking hook. They recorded whether the next call after a block kept or changed `tool_input`, which drives the changed-call ratio in `mashu status`.
- If Mashu's database is unreachable, the hook allows the call through. An unreachable database is not evidence against the action being taken.

Bootstrap delivers rules at session start, and guards deliver rules right before matching operations.

## 6. Temporary Context

Conditions with a clear end time, such as maintenance windows or quota reset times, go into Temporary Context. They require no review or manual retirement and expire automatically. Maximum duration is 14 days. Rules needed longer than that require normal Memory evidence.

Only the user creates Temporary Context, via the CLI, TUI, or desktop app. Agents have no write path. Like `project` rules, entries can target every session (`project_id IS NULL`) or multiple Projects (`temporary_context.project_id` and `temporary_context_project`), counting toward each target Project's Temporary budget. Expiry can be edited within 14 days from the time of edit. Conditions given an expiry at creation drop out of delivery automatically on expiry without extra approval. Mashu does not add expiry to Memory or build a general condition engine.

Pressing `c` in the Memories TUI or using the desktop app converts between active Memory and Temporary Context in either direction. Converting from Memory requires an expiry, retires the original Memory as `relocated` with the destination ID, and creates a Temporary Context keeping its wording and Projects (including multiple Projects). The desktop app also allows changing target Projects or wording and converting `topic` Memory by choosing a delivery scope. Converting back ends the Temporary Context immediately and creates an active Memory with the chosen wording (and chosen delivery, topic, and reason in the desktop app). Unrelated `withdrawn` or `legacy` conflicts are never overwritten, and if capacity checks reject the conversion, the original entry remains active. The TUI's one-key conversion excludes `topic` Memory because its trigger cannot be carried over.

Pressing `r` on the same screen ends a selected Temporary Context immediately after confirmation, preventing mistakenly added notes from continuing to be delivered until expiry. Rows are not deleted: `expires_at` is set to the current timestamp just as on natural expiry, and a `temporary_ended` event is logged.

## 7. Interfaces

### 7.1 Memory MCP tools

<details>
<summary>Memory MCP tools (11)</summary>

| Tool | Purpose |
|---|---|
| `session_bootstrap` | Returns the contents in Section 5.1. Called once at session start |
| `pain_report` | Records an incident in `ledger` and returns matching `ledger` rows, tombstones, and active Memory. Creates a candidate when applicable. For `prevention_kind='rule'`, `prevention` becomes the candidate wording and is capped at the wording limit (default 120 characters), with rationale and context placed in `what`. Incidents are limited to cases where wrong work actually occurred. When a delivered rule was not followed, name that active Memory in `violated_memory_id` (Section 3, step 0). When the knowledge already lived in a Task's state or rulings, pass `ignored_task_id`, or pass `ignored_source` for an instruction file or skill, creating no candidate |
| `memory_list` | Lists active Memory reaching a given Project. `always` (or `global`) returns rules pushed to all sessions. Passing `topic` returns that topic's trigger, `source` (plus `source_path` and `source_exists` for vault notes), and rule texts, and logs the read per session in `event_log` |
| `memory_get` | Returns wording, revisions, evidence, and retirement details for a given Memory. Retired Memory wording is readable only via explicit lookup |
| `memory_nominate` | Creates a pending successor candidate for an agent's own `replace` proposal without admitting it. Recorded with `kind = 'proposed'` and never merged into other candidates. Wording is capped at the limit (default 120 characters), with rationale in `why` |
| `memory_admit` | When Agent approval is off, creates a candidate with the quoted instruction without admitting it. When on, requires approval provenance to admit. Given wording (up to 120 characters, rationale in `why`), creates and admits in one call, stopping and returning the candidate if it merged into an existing candidate or hit unresolved `withdrawn` or `legacy` conflicts. Admitting by candidate ID requires the read nomination `version`. Specifying a new topic with a trigger (and optional `topic_source`) creates the topic alongside the Memory. Stores actor agent separately from `user_instruction` provenance, and returns the original response on request replay |
| `memory_change_propose` | Creates or updates an agent-initiated `retire`, `replace`, `restore`, or `redeliver` proposal. `redeliver` changes delivery without altering wording, creating a new topic at apply time when given name and trigger. `replace` pins the successor nomination `version` and delivery settings |
| `memory_change_apply` | Verifies proposal `version`, target revision, conflicts, approval provenance, and request ID to apply once. Refuses to apply `replace` proposals when Agent approval is off |
| `memory_redeliver` | Creates and applies a user-instructed delivery change in one transaction. Takes a single Project and preserves extra target Projects if the owning Project stays unchanged. Records the instruction quote and conversation reference as evidence, and returns the original response on request replay |
| `memory_change_instructed` | Creates and applies a user-instructed `retire`, `replace`, or `restore` in one transaction, including creating the successor candidate for `replace`. When Agent approval is off, stops after creating the `replace` proposal so the user applies it in review. Records the instruction quote and conversation reference as evidence, and returns the original response on request replay |
| `memory_change_withdraw` | Withdraws a pending Memory change that is no longer needed, with a reason. Cannot withdraw a `replace` queued under a user instruction (where the successor's kind is `user_explicit`) |

</details>

Project State tools are documented in [Project State Specification](project-state.md), Section 12.1.

### 7.2 CLI

<details>
<summary>CLI commands (20)</summary>

| Command | Purpose |
|---|---|
| `mashu` | Interactive dashboard for humans with Attention, Memories, Work, and Settings & health views |
| `mashu gui` | Serves a read-only overview on `127.0.0.1` with no write paths |
| `mashu desktop-backend` | Child process for the desktop app. Speaks line-delimited JSON over stdin/stdout for the same human actions and queries as the TUI. Without `MASHU_DESKTOP_APP=1` set by the app, refuses requests to enable Agent approval |
| `mashu status` | Shows total active Memory and budget usage (`always` usage and heaviest Project), pending counts, recent `ledger` entries, suspected delivery failure counts broken down by route (pushed rule, unread topic, read topic, guard, unknown), per-topic guard firing counts over the last 30 days, and recorded next-call counts with the changed ratio |
| `mashu review` / `mashu review --changes` | Read, edit, apply, decline, or withdraw nominations and Memory change proposals |
| `mashu remember <body>` | Explicit user entry that becomes active immediately via CLI. Wording is capped at 120 characters, with rationale saved in evidence via `--why`. For `withdrawn` or `legacy` conflicts, shows reasons and requires confirming each ID. Passing `--until` creates a Temporary Context |
| `mashu retire <id> --reason <r>` | Retires a Memory. Reason is required and `withdrawn` is recorded. If a similar rule later appears, this reason is shown for confirmation |
| `mashu restore <id> --reason <r>` | Restores a retired Memory directly as a user action. Reason is required, and the retirement stays in history. If restored wording conflicts with `withdrawn` or `legacy` Memory, shows reasons and asks confirmation (`--force` confirms) |
| `mashu revise <id>` | Revises wording (user only) |
| `mashu show <id>` | Displays one Memory, candidate, `ledger` row, or Memory change proposal with evidence and history |
| `mashu memories` | Lists Memory. Defaults to active, with `--retired` showing retired rules and reasons |
| `mashu pain` | Manual incident recording from CLI. `--violated <id>` names an active Memory not followed, `--ignored-task <id>` names a Task whose state was unused, and `--ignored-source <file>` names an unused instruction file or skill |
| `mashu ledger` | Browse `ledger` |
| `mashu guard <action>` | Guard lookup. Prints rules for the topic bound to `action` and exits with code 2 if rules exist. Invoked by the PreToolUse hook to attach context. `--outcome same\|changed --topic <name>` records `guard_followed` and is not called by the current hook |
| `mashu approval [on\|off]` | Show or toggle Agent approval (user only). Turning on requires terminal confirmation |
| `mashu deliver <id> <delivery>` | Change delivery scope. Move to a topic with `--topic <name>`. For `project`, repeat `--project <name>` for every target Project (omitted Projects stop receiving it) |
| `mashu topic` | List, create, edit, and remove topics (user only). Only topics without active rules can be removed: unused topics are deleted, while topics referenced by retired rules or proposals are archived. `mashu topic show <name>` prints rule wording. `--edit <name> --action <act>` binds an action and `--no-action` clears it (lists and show display `before: <act>`). `--source <path>` (`--add` / `--edit`) sets a source and `--source -` clears it |
| `mashu project` / `mashu folder` | List and manage Projects and cwd mappings (user creates only). `mashu project --remove <name>` rejects Projects still referenced by active Memory, routes, open Tasks, open topics, active Temporary Context, or pending candidates/proposals, listing what remains. Unused Projects are deleted, and Projects referenced by historical records are archived (hidden from lists, name cannot be reused) |
| `mashu bootstrap` | Print startup delivery contents and token counts |
| `mashu admin migrate` | Apply database migrations |

</details>

Commands representing user decisions (`remember`, `retire`, `restore`, `revise`, `deliver`, `review` with `--admit`, `--decline`, `--apply-change`, or `--decline-change`, `task close`, and `task reopen`) fail unless both stdin and stdout are attached to a terminal. `review --withdraw-change` runs without a terminal, except it refuses to withdraw a `replace` queued under a user instruction. This prevents agents from executing user decisions from their own shell, while remaining bypassable if a terminal is intentionally allocated.

The Review UI provides list and detail screens for nominations and Memory change proposals. The Memory change detail screen displays target wording, target revision, retirement kind, entered reason, evidence, conflicts, and successor or relocation target together. Editing the reason advances the proposal `version`. Pressing `y` applies directly and serves as `user_direct` approval without a second confirmation. Items with `withdrawn` or `legacy` conflicts reject `y` until the last page has been viewed, because which page shows the reasons depends on text length. If the target revision or conflicts changed after display, applying halts and returns to page one so the updated details are read. If the store rejects an action (such as for capacity), no decision is recorded, the screen stays on the proposal, and the rejection message appears inline.

There is no batch-approve key. Whether a rule deserves startup budget is decided one item at a time from its evidence. Postponing (`s`, reason required) is separate: status stays `pending` with `deferred_at` and a reason, hiding it from the default list. Because postponing is not a decision, pending counts and direct short-ID commands remain unchanged, and `mashu review --all` brings postponed items back into the list.

The Memories view in the dashboard browses and searches active and retired Memory plus unexpired Temporary Context. Memory details include evidence, revision history, retirement kind, and successor or destination. Users can directly remember, edit Memory and Temporary Context, add and end Temporary Context, retire, and change delivery or topic one item at a time. The delivery picker lists all three scopes with one-line descriptions, and topics can be picked from a numbered list or created inline with name, Project, and trigger. Proposal review opens from Attention or `mashu review --changes`.

`mashu gui` offers a read-only browser view of the same data. It lists Memory, Temporary Context, Tasks, pending nominations, and Memory changes without truncating text, with detail pages showing history for Memory and Tasks. It exposes no write routes, rejects non-`GET`/`HEAD` requests with `405`, and begins every page transaction with `BEGIN READ ONLY`. Having a localhost write endpoint would let an agent with shell access approve items as the user, breaking the separation between agent proposals and user approval (Section 4.1). It binds strictly to `127.0.0.1` and rejects requests whose `Host` header is not a loopback address.

The desktop app (`desktop/`) performs all the same human actions as the TUI inside a window and posts OS notifications when pending candidates, Memory change proposals, or close proposals increase. Per-screen decision logic lives in UI-independent functions (`review_actions`, `memory_actions`, `task_actions`, `application`) shared by both TUI and desktop app. Accepting a Task close proposal succeeds only when the displayed proposal and state timestamp still match current state. When applying a Memory change fails due to a stale read, Mashu re-proposes against the current target and conflicts and returns the refreshed proposal. Editing a reason succeeds only when the displayed proposal `version` and target revision still match. The app spawns `mashu desktop-backend` as a child process communicating strictly over stdin and stdout without opening a port, avoiding the localhost write endpoint that `mashu gui` avoids. Admission runs through the same `review_actions.admit` as the TUI, returning the latest candidate without admitting on version mismatch while still committing refreshed conflicts. Requests run over a persistent connection. Concurrent requests from a screen arrive as one `batch`, running across up to 4 connections in parallel when all are read-only. Previously visited screens render immediately from cached results while refreshing in the background. Connections default to `default_transaction_read_only`, executing read-only queries statement by statement without opening explicit transactions to save `BEGIN`/`COMMIT` round-trips, while write requests open `BEGIN READ WRITE`. Independent reads are sent together via pipeline mode. Dropped database connections are reopened automatically, retrying read-only requests. Because `mashu desktop-backend` can itself be launched from a shell, its boundary against agents is identical in strength to the CLI and TUI.

Arguments accepting IDs resolve by prefix match against the displayed short ID (first 8 characters). Requiring full UUIDs when lists show short IDs would force users to type values not shown on screen. Prefixes shorter than 4 characters or matching multiple rows are rejected with the matching candidates listed.

`show` reads a Memory, candidate, or `ledger` row non-interactively by ID. The dashboard's Memories view also shows Memory evidence and revision history, without covering candidates or standalone `ledger` rows. Because `ledger` references explain why a Memory occupies delivery capacity, both paths keep them inspectable before retiring a rule.

## 8. Schema (13 Memory tables)

<details>
<summary>Table overview</summary>

```
project                    List of Projects. Created and removed by user only. Projects referenced by historical records are archived. Tasks belong here too
route                      Mapping from cwd to project
ledger                     Incident reports, instructions, and other evidence. Append-only
trace                      Historical rows only, no new writes. Same for ledger.from_trace
memory                     Rules. Active/retired plus retirement kind, successor, and relocation target
memory_project             Additional Projects reached by a project-scoped Memory beyond its owning Project
topic                      Work-scoped rule groups: name, Project, trigger, action, and source. Created by user, or by agent only during explicitly instructed admission or delivery change
memory_revision            Wording revision history. Append-only
nomination                 Admission candidates: pending / admitted / declined
memory_change              Proposals to retire, replace, restore, or redeliver existing Memory
temporary_context          Time-bounded conditions
temporary_context_project  Additional Projects reached by a Temporary Context beyond its owning Project
event_log                  Log of all operations. Append-only
```

</details>

Project State tables and shared tables (`setting`, `schema_migration`, `oauth_code_used`) are documented in [Project State Specification](project-state.md), Section 13.

No `pgvector` or embedding models are used. The only extension is `pg_trgm`.

Nominations returned by `memory_nominate` and by a stopped `memory_admit` carry `version`, `evidence` (supporting `ledger` rows), and `conflicts` (IDs of conflicting retired Memory). Every change to wording, project, kind, evidence, or conflicts increments `version`, and `memory_admit` by candidate ID requires matching the read `version`. Although the `conflicts` array has no foreign key constraint, Memory rows are never deleted (only retired), so recorded IDs always resolve later.

`memory_change` stores target Memory ID and revision, operation, change payload, evidence, proposer, `version`, status, approval provenance, and idempotency request ID. A `replace` proposal takes the read successor nomination `version` and snapshots the successor's wording, Project, kind, evidence, and conflicts. If the successor changed before proposal or before apply, Mashu rejects and requires re-reading and updating the proposal. While a `replace` proposal is pending, no further incidents or instructions merge into the successor candidate, and admitting that candidate standalone is blocked. Declining or withdrawing a `replace` proposal also declines its successor candidate so it does not return to the queue. Successor delivery and project are pinned on the proposal, defaulting to the old Memory's values. Changes go into `successor_settings` (`delivery`, `project_id`, and `topic` when applicable) inside the proposal version and are logged on the apply event. Retiring the old Memory and admitting the successor commit in the same transaction. Because `replace` can only use `retirement_kind = 'superseded'`, omitting it fills in `superseded`.

Structural errors on proposals are validated together before reading the database and returned all at once (as a `problems` list in MCP), including missing required fields for the operation, fields disallowed for that operation, and malformed evidence items. Returning one error at a time would force agents to retry once per rule discovered. Each evidence item must point to its source (`id` for `ledger` or `trace`, `ref` for `artifact`) and describe what was learned in `observation`. Observation-only items without a source are rejected. Because user statements in conversation have no `ledger` row, pass `kind = 'artifact'` with a conversation reference in `ref` and quote the statement in `observation`.

A `redeliver` proposal carries only the new delivery settings in `successor_settings` for an active Memory, leaving wording and ID unchanged. Rationale goes in the evidence `observation` rather than the retirement reason field. When targeting a topic that does not exist yet, its name, `topic_trigger`, and Project are stored on the proposal and the topic is created inside the apply transaction. If a topic with the same name was created in the meantime with a different trigger or Project, applying fails and requires re-reading and updating the proposal. Agents propose delivery changes through this path, and users either press `y` one by one in review or instruct immediate application. `event_log` records retirement kind, reason, relocation target, actor, and separate approval provenance at decision time. Approval provenance is not an authentication credential.

When the user explicitly instructs a delivery change only, `memory_redeliver` handles it in one call: reading the target's current revision, creating a `redeliver` proposal with the instruction quote and conversation reference as artifact evidence, and applying it in one transaction. The resulting proposal, approval provenance, and event match calling propose and apply separately. Omitting Project keeps the Memory's Project for `always` and `project`, uses the existing topic's Project for an existing topic, and lists globally for a new topic. Replaying a request ID returns the initial result, and the same request ID cannot be reused for a different change or passed to `memory_change_apply`.

When the user explicitly instructs `retire`, `replace`, or `restore`, `memory_change_instructed` likewise completes it in one call. Splitting into two calls would make the agent copy target revision and timestamps and assemble evidence objects by hand, inviting shape errors. The server reads the current target revision and timestamp, creates the successor candidate from wording (up to 120 characters) and `why` for `replace`, builds the proposal with the instruction quote and conversation reference as artifact evidence, and applies it in one transaction. The resulting candidate, proposal, approval provenance, and event match separate calls. A `replace` successor never merges into a similar pending candidate because merging would adopt text the user did not instruct. `retire` takes no kind and records `withdrawn`. `relocated` (pointing to a destination Temporary Context) remains on the proposal path. If successor or restored wording conflicts with `withdrawn` or `legacy` retired Memory and the instruction does not address those conflicts, Mashu returns the conflicts without writing. Restoring a `withdrawn` or `legacy` Memory also requires `reversal_instruction` addressing that retirement. Home directory prefixes in conversation references are rewritten to `~` before banned-pattern checks, while other banned patterns reject naming the offending field. Agent-initiated change proposals still go through `memory_change_propose`.

Writes are serialized. Because multiple MCP processes and CLI invocations write to the same knowledge state concurrently, capacity checks and candidate creation acquire an advisory lock first. Without it, two concurrent writes could both claim the last remaining slot of capacity.

The advisory lock prevents concurrent writes between matching and candidate creation. Duplicate incidents reported across different days are handled by matching against pending candidates and appending evidence (Section 4.1).

Finalizing a candidate uses a separate lock. If an existing candidate was finalized between matching and writing, Mashu treats the incoming report as a new candidate rather than losing the report. The user can decline any duplicate candidate.

## 9. What Mashu does not have

| Omitted feature | Reason |
|---|---|
| End-of-session extraction, background workers, or sweepers | Speculative recording conflicts with the evidence requirement (Section 2) |
| `pgvector` / embeddings | No agent-facing search. `pg_trgm` suffices for matching |
| Agent-facing Memory search | Replaced by full startup push plus two-stage topics (Section 5) |
| Delivering unreviewed knowledge | Unconfirmed knowledge is never delivered, keeping the trust boundary simple |
| Batch review | Candidates are kept few and judged individually |
| Review due dates, stale lists, or duplicate-pair scanners | All active Memory within budget fits human visual inspection (Section 4.3) |
| Generic Entity / Version / Proposal tables | `memory`, `memory_revision`, `nomination`, and `memory_change` suffice |
| Work state inside Memory | Handled separately as Project State ([Project State Specification](project-state.md)) |
| Knowledge type taxonomy | Evidence-gated rules need no upfront taxonomy. Add only if needed |

## 10. Evaluating delivery and checking recurrences

Three signs indicate that delivery is working well.

- Review takes only a few minutes per week
- After a rule is admitted to Memory, the same incident stops appearing in `ledger`
- The user knows every line in bootstrap (capacity caps are working)

When an incident recurs despite an admitted rule, diagnose it as follows.

When `pain_report` names `violated_memory_id` or matches an active Memory at or above the similarity threshold, Mashu creates no candidate and logs `delivery_failure_suspected` in `event_log` (Section 3). `mashu status` displays the last 30 days' counts broken down by delivery route.

For rules delivered at session start, check whether the wording makes it clear to an agent which task the rule applies to. If a rule was forgotten midway through a long session, consider moving it to a topic bound to an action so it appears right before the relevant operation.

For a topic, the event records whether the reporting MCP session fetched the rules. Use that status to decide what to check.

| Topic fetch status | What to check |
|---|---|
| Not read | Whether the trigger line clearly identifies the relevant work |
| Read | Whether the wording is clear, or whether it also needs delivery right before the operation |
| Action-bound topic with no confirmed fetch (`guard`) | Whether the relevant tool call is mapped to the action |

Reports from the CLI cannot identify a session and are counted as unknown, except when an action-bound topic has no confirmed delivery, which counts under `guard`.

If first-time incidents cause frequent damage, consider relaxing the evidence threshold in Section 2.
