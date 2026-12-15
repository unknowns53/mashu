# Using Mashu

English | [日本語](usage.ja.md)

[README](../README.md) | [Setup](setup.md) | [Reference](reference.md) | [Development](development.md)

## Contents

- [Interfaces](#three-interfaces-for-the-user) / [Uramashu](#uramashu) / [Updating](#updating)
- [How a rule becomes a Memory](#how-a-rule-becomes-a-memory) / [Adding directly](#adding-a-rule-directly) / [Recording an incident](#recording-an-incident) / [Review](#reviewing-candidates)
- [Delivery](#how-delivery-works) / [Capacity](#capacity) / [Topics](#topics) / [Topic source](#topic-source)
- [Projects and folders](#projects-and-folders) / [Creating and resuming Tasks](#projects-and-tasks) / [Closing a Task](#closing-a-task)

## Three interfaces for the user

All three interfaces use the same database. The browser view is read-only.

| Interface | How to launch | What it does |
|---|---|---|
| Desktop app | Open Mashu from the system tray or menu bar | Supports all TUI operations and sends a notification when new items need review |
| TUI | `mashu` with no arguments | Review, browsing and editing Memory and Tasks, and settings |
| Browser view | `mashu gui` | Read-only view of Memory, Tasks, and review candidates |

<details>
<summary>What each screen of the desktop app does</summary>

| Screen | What it does |
|---|---|
| Inbox | Lists candidates, Memory change proposals, and close proposals. Accept, reject, postpone, and edit wording for candidates. Apply, reject, or withdraw proposals. Accept or reject close proposals. When accepting into a topic, you can create a new topic on the spot |
| Memory | Browse and search active and retired Memory, Temporary Context, and Topics. Inspect provenance and revisions. Add rules directly, edit wording and reason, change delivery scope, retire and restore, and convert between Memory and Temporary Context |
| Work | Active, paused (dormant), and closed Tasks and Projects. Create, edit, extend lease, pause (mark dormant immediately), close, and reopen Tasks. Create, edit, and remove Projects, and add or remove folders. A Project can register a folder at creation time. Entering a ruling or decision ID (first 8 characters are enough) or a search term highlights matching items and Current State fields in the selected Task, expands collapsed sections, and scrolls to the first match |
| Settings | Status (capacity, counts, mistakes despite existing knowledge), Delivery (Session preview and Delivery limits), Folders (Project mappings and ignored folders belonging to no Project), General (Agent approval toggle, Start at login, Language), and Updates (Version, updates, and applying migrations) |

Under Memory > Records (Ledger), you can search incident reports, directly added rules, user instructions, and agent replacement drafts. Under Settings > Status, Records added shows the count of all records added in the last 30 days.

</details>

Ledger entries, Memory revisions, Task rulings, checkpoints, artifacts, past attempts and decisions, and `event_log` are historical records and cannot be edited from any interface.

<details>
<summary>Detailed operations and constraints (desktop app, TUI, browser view)</summary>

**Desktop app**

Editing turns the detail view into inline inputs. Press `⌘/Ctrl + Enter` to save and `Esc` to cancel. Navigate lists with `↑`/`↓` or `j`/`k`, and press `/` to move to the search box. Operations that re-add a retired rule, create a Task when similar open Tasks exist, remove items, or apply migrations show the reasons or candidates and ask for confirmation first. Session preview shows what a session opened in the entered directory will receive. Unlike the TUI preview, it does not write a delivery record. Under Settings > Status, Mistakes despite existing knowledge lists incidents where knowledge already existed in Memory, a Task, or an instruction file in reverse chronological order, showing where the knowledge lived and how many times the same location was named. Rules and Tasks can be opened directly from that list. Closing the window leaves the app in the tray, and clicking the tray icon (or the Dock icon on macOS) opens it again. Use Quit in the tray menu to exit. Checking Start at login under Settings > General > Startup launches the app automatically on login. The UI language switches between Japanese and English. CLI and TUI messages are English only.

**TUI**

The TUI has four areas (Attention, Memories, Work, Settings & health) and supports nearly the same operations as the desktop app. Move with arrow keys or `j`/`k`, press `Enter` to open, and press `Esc` or `←` to go back one level. `q` exits Mashu from any screen, and `?` displays the key bindings for the current screen. Pressing `e` opens inline editing, where `Enter` saves. If `VISUAL` or `EDITOR` is set, editing opens in that editor.

**Browser view (`mashu gui`)**

The browser view listens on `127.0.0.1` and lays out wide lists without truncating rule text. Memory can be filtered by status, delivery scope, Project, topic, and substring match on wording. Tasks can be filtered by state and Project. Admission and editing are not available. Requests other than `GET` and `HEAD` are rejected with `405`, and the database transactions that render pages run `READ ONLY`.

~~~bash
mashu gui
mashu gui --port 8700 --no-open
~~~

</details>

## Uramashu

Uramashu (裏摩周) shows open Tasks across Projects. To install it, go to **Settings > General > Uramashu** and choose **Install**. Mashu downloads the matching version from GitHub Releases and adds Uramashu to the sidebar. If you already have `uramashu.pyz`, choose **From a file…**

Each dot represents one Task. Its position shows when the Task last changed, and its color and shape show the phase. Select a Project name to expand its Tasks, or a date cell to see only the Tasks last updated that day. Choose **Open in Work** to edit a Task.

Choose Uninstall on the same Settings screen to remove it. Tasks and local `.pyz` files are left untouched.

## How a rule becomes a Memory

Memory is bounded to a size that allows delivering every applicable rule at session start. When an agent fails to follow a delivered rule, the incident specifies that rule via `violated_memory_id` so recurrences are counted. When a hook or validator can prevent a mistake directly, prefer that over adding a rule.

A rule can enter Memory in three ways.

1. An agent reports an incident. When a mistake causes harm, the agent calls `pain_report` to write what went wrong and the rule that would have prevented it to the Ledger. If no rule covers it yet, Mashu creates a candidate waiting for approval, and the user accepts or rejects it in review.
2. The user says to remember something in conversation. The agent calls `memory_admit` with the wording and the user's quoted instruction. By default, this creates a candidate only, and the rule does not enter Memory until the user accepts it in review. The quoted instruction and conversation reference appear as provenance on the candidate. Turning on Agent approval (in the desktop app under Settings > General, in the TUI under Settings > General, or via `mashu approval on`) lets the agent admit such rules immediately. Enabling it from the CLI requires confirmation on a terminal so an agent cannot turn it on from its own shell.
3. The user adds a rule directly. Adding through `mashu remember`, the desktop app, or the TUI puts the rule directly into Memory without review.

Some `pain_report` calls do not create a candidate. One case is when a rule was already delivered and not followed. The agent passes that rule as `violated_memory_id`, and Mashu records it as a suspected delivery failure. Another case is when the knowledge already existed in a Task, `CLAUDE.md`, or a skill and was not used. The agent passes `ignored_task_id` or `ignored_source`, and Mashu counts it without creating a new rule. Those counts appear on the `unused` line of `mashu status`. In both cases, the problem is treated as a delivery failure rather than a missing rule.

For existing Memory, retiring, restoring, and changing delivery scope take effect immediately when an agent acts on an explicit user instruction. Replacing a rule takes effect immediately only when Agent approval is on. When it is off (the default), the replacement is queued as a proposal waiting for user review. Changes initiated by an agent on its own are always queued as proposals for the user to apply or reject.

## Adding a rule directly

Because rule text is delivered to every matching session, write only the rule itself within the text limit (default 120 characters). Pass rationale, measurements, dates, and background via `--why` (up to 500 characters). `--why` is saved in the Ledger as provenance and shown by `mashu show`, but is not delivered to sessions.

~~~bash
mashu remember "Run migrations before restarting the service"
mashu remember "Run migrations before restarting" --why "a restart against an old schema broke the API"
mashu remember "Deploy from the release branch" --project deployment
mashu remember "Keep the win rate between 40 and 60 percent" --topic difficulty
~~~

Delivery defaults to `always` when no scope is given, becomes `project` with `--project`, and becomes `topic` with `--topic`. Repeating `--project` delivers the rule to all specified Projects. See [How delivery works](#how-delivery-works) for how scopes differ.

For time-bounded conditions, pass `--until` to add a Temporary Context. It requires no review and expires automatically. The maximum duration is 14 days, and `--until` cannot be combined with `--project`, `--delivery`, `--topic`, `--force`, or `--why`. Pressing `c` in the TUI's Memories view converts between `always` or `project` Memory and Temporary Context. Rules or temporary notes spanning multiple Projects keep all assigned Projects across conversion. `topic` Memory cannot be converted because doing so would drop its trigger condition.

~~~bash
mashu remember "The staging host is down" --until 2d
~~~

## Recording an incident

In the desktop app, open Memory > Records and select Add. In the Record an incident form, enter what went wrong and how to prevent it.

Everything an agent records through `pain_report` can also be entered from the CLI with `mashu pain`. Record only incidents where missing knowledge led to actual wrong work. Do not record the friction of looking something up again.

| Option | When to use | Effect |
|---|---|---|
| None (`--prevention-kind rule`) | No rule existed for something that should be recorded | `--prevention` becomes the candidate's wording (up to the rule text limit, default 120 characters). Put background in `--what` |
| `--prevention-kind work --task TASK` | A one-time fix is enough | Creates no candidate and appends the item to that Task's next actions |
| `--violated MEMORY` | A delivered Memory was not followed | Creates no candidate and records a suspected delivery failure |
| `--ignored-task TASK` | Knowledge existed in a Task's state or rulings but was not used. Add `--ignored-decision` when a specific past decision applies | Creates no candidate and increments unused existing knowledge |
| `--ignored-source FILE` | Knowledge existed in `CLAUDE.md`, `AGENTS.md`, or a skill but was not used. Pass a path relative to `~` or the repository, or `skill <name>` | Same as above |

<details>
<summary>Examples by incident type</summary>

~~~bash
mashu pain --what "Deployed twice" --prevention "Check the release ledger"
mashu pain --what "Deployed twice" --prevention "Check the release ledger" --violated 5e6f7a8b
mashu pain --what "Re-proposed a settled change" --prevention "Weigh the task rulings" --ignored-task 1a2b3c4d
mashu pain --what "Bad export" --prevention "Validate the manifest" --prevention-kind work --task 1a2b3c4d
~~~

</details>

When `--prevention` is similar to an existing active Memory (`pg_trgm` similarity of 0.45 or higher), Mashu also skips creating a candidate and records a suspected delivery failure. Because trigram similarity cannot detect Japanese paraphrases, pass `--violated` explicitly whenever you know which rule was missed.

## Reviewing candidates

Running `mashu review` with no arguments opens the TUI.

<details>
<summary>Examples of accepting, rejecting, and applying proposals</summary>

~~~bash
mashu review                      # Review candidates one by one in the TUI
mashu review --list               # List candidates only (--all includes postponed ones)
mashu review --admit 1a2b3c4d --version 3 --delivery project --project deployment
mashu review --decline 1a2b3c4d --reason "Too specific to one run"
mashu review --changes            # Review Memory change proposals in the TUI
mashu review --apply-change 1a2b3c4d --version 2
~~~

</details>

In the TUI, press `y` to accept and choose a delivery scope, `e` to edit wording, `r` to reject, and `s` to postpone. Postponing temporarily hides a pending candidate from the list, and `d` toggles hidden candidates back into view. If acceptance fails because a budget is exceeded, press `e` to shorten the text and try `y` again.

When accepting from the CLI, pass the version you read in the list to `--version`. If the candidate changed after you read it, acceptance is rejected and it stays pending.

## Closing a Task

Only the user can close a Task. When an agent judges that work is finished, it places a reasoned proposal with `task_propose_close`, and the user either accepts that proposal or closes the Task directly with an outcome (`completed`, `abandoned`, or `superseded`).

~~~bash
mashu task close                  # Open a screen listing open Tasks and close proposals
mashu task close 1a2b3c4d --outcome completed --reason "Merged and released"
mashu task close 1a2b3c4d 5e6f7a8b --outcome superseded
mashu task reopen 1a2b3c4d
~~~

In the interactive `mashu task close` screen, Tasks with proposals appear at the top. Press `Enter` to accept the selected proposal, `c`, `a`, or `s` to pick an outcome yourself, or `y` to accept every proposal in the list at once. Proposals whose Task state changed after the proposal was made (marked with `◌`) are excluded from batch acceptance and must be confirmed one by one.

## Updating

The desktop app checks release tags on `origin` at startup and once a day. A banner below the sidebar appears when a stable release is newer than the app or the checkout. Choosing **Update** under **Settings > Updates > Version** stops the backend and starts a three-step update.

1. Fast-forward `main` in the checkout to that release tag
2. Run `uv sync --extra mcp` and `mashu admin migrate`
3. Replace the app with the artifact from GitHub Releases and restart it

On Windows, `uv sync` fails if an agent session is open with an MCP server registered through `mashu.exe`. Close that session before updating, or re-register through `python.exe` as described in [Windows registration](setup.md#windows-registration).

The same update can be run via script from the checkout, executing the three steps in the same order and restarting the app at the end. On Mac, `/Applications/Mashu.app` is replaced. On Windows, the installer re-runs. The scripts verify downloaded artifacts against `SHA256SUMS` from the release before using them.

| Target | macOS | Windows |
|---|---|---|
| Latest stable release | `tools/update.sh` | `tools\update.ps1` |
| Latest release including prereleases | `tools/update.sh --pre` | `tools\update.ps1 -Pre` |

<details>
<summary>Update preconditions, logs, and prerelease handling</summary>

- The updater stops before making changes if the checkout has uncommitted changes to tracked files, the current branch is not `main`, or `main` contains commits missing from the release tag. This includes documentation changes. If an update fails partway through, choose Update again to resume.
- Locally built apps compare only the checkout version and show no banner if the backend version cannot be read. Locally built apps (including local release builds) update only the checkout, so rebuild and restart the app afterward. On Windows, the app launches the backend with `.venv\Scripts\python.exe -m mashu`.
- If the app's settings point to a different checkout, the update script makes no changes and prints the configured checkout path.
- In-app updates never select prereleases such as `4.2.0-beta.1`, regardless of the installed version. Only `--pre` (`-Pre` on Windows) installs prereleases. An app running a prerelease can still update from inside the app once a newer stable release is published.
- In-app updates append each step, `mashu admin migrate` output, and any failure reason to `update.log` (`~/Library/Application Support/dev.mashu.desktop/update.log` on Mac, `%APPDATA%\dev.mashu.desktop\update.log` on Windows). Because the Windows installer runs after the app exits and cannot report back to the UI, the app logs its running version on the next launch after replacement. If `update.log` cannot be written, the update does not start. Script updates print progress to the terminal and do not write to `update.log`.

</details>

## How delivery works

Agents do not know what they do not know, so rules left to search go unread when needed. Mashu therefore provides no Memory search tool for agents. Instead, `session_bootstrap` delivers all applicable Memory together at session start.

| Delivery scope | Sessions that receive it | When delivered | Best suited for |
|---|---|---|---|
| `always` | Every session | Session start | Rules that apply to all work |
| `project` | Sessions opened in any folder mapped to the chosen Projects | Session start | Rules needed in one or more specific Projects |
| `topic` | Sessions matching the topic's Project, or all sessions if no Project is set | Only a one-line heading at startup. Full text is read when the agent begins that work | Rules needed only during a specific kind of work |

`project` narrows by where you are working, and `topic` narrows by what kind of work you are doing. Although `topic` does not push its full text at startup, its heading and trigger line are delivered every time so the agent knows what exists and when to read it.

`session_bootstrap` returns its sections in a fixed order.

1. `always` Memory
2. Current Project Memory
3. Topic headings (name, rule count, trigger)
4. Active Task cards (full Task ID, name, goal, status, phase when set, detail counts, last verified time)
5. Active Temporary Context
6. Count of candidates waiting for review

Topic bodies and sources, Task approach, open questions, blockers, next action bodies, Ledger entries, and dormant or closed Tasks are not delivered at startup. Agents call `task_get` to read full state before continuing a Task.

### Capacity

To keep every applicable rule deliverable at session start, Memory budgets are capped. Any change that would exceed a limit is rejected, along with the remaining room and ways to free space.

~~~text
Total                 4000 tokens
Memory                2000 tokens (always up to 800. Each Project plus always up to 2000)
Task cards             800 tokens / session (200 per Task. Overflow Tasks list names only up to 200)
Task detail            800 tokens / Task (not pushed at startup)
Topic body             800 tokens / topic (not pushed at startup)
Temporary Context      400 tokens
~~~

<details>
<summary>How topic headings, Task cards, and limit edits are calculated</summary>

Topic heading lines count toward the Memory budget. Headings for topics without a Project count toward `always`, and headings for topics with a Project count toward that Project. The Task card total budget is enforced at delivery time. Most recently active Tasks get full cards first, and remaining Tasks appear as short ID, name, and last activity date only.

Budgets and the rule text length limit (default 120 characters) can be changed in the desktop app under Settings > Delivery > Delivery limits, or in the TUI under Settings > Delivery limits. Values are stored in the database `setting` table. Write checks and `session_bootstrap` read them on every call, so changes take effect immediately after saving. Limits embedded in MCP tool descriptions are read at server startup, so agents see updated descriptions in the next session. Lowering a limit below current usage deletes nothing, but writes that increase usage are rejected while usage remains over the limit, and older Task cards stop being delivered first. The per-Task user ruling count (default 10), ruling wording length (default 120 characters), and ruling quote length (default 300 characters) can be changed on the same screen. Lowering the count deletes no existing rulings and only rejects writes that would add more.

</details>

## Projects and folders

A Project defines the scope of rules and Task cards delivered to sessions opened in a repository, and owns Tasks. Folders (routes) map working directory path prefixes to Projects. `mashu bootstrap` and `session_bootstrap` resolve the current directory through folder mappings to pick a Project. For sessions not opened inside a Project directory, such as a chat gateway, specify the Project with `mashu bootstrap --project <name>` or `session_bootstrap(project=...)`. Unrelated directories can be marked with `--ignore` so they explicitly belong to no Project.

~~~bash
mashu project
mashu project --add deployment --about "Production releases"

mashu folder
mashu folder --add /work/service --project deployment
mashu folder --ignore /work/scratch
mashu folder --remove /work/service
~~~

A `project`-scoped Memory can be delivered to multiple Projects. When several repositories share a rule, store one Memory and select all target Projects in its delivery settings. In the desktop app, check each Project on the delivery form. In the TUI, enter comma-separated names. Capacity is checked against each target Project.

~~~bash
mashu deliver 1a2b3c4d project --project enrai --project marimo
~~~

<details>
<summary>Conditions for removing or archiving a Project</summary>

A Project can be removed with `mashu project --remove <name>`, `x` in the TUI, or Remove in the desktop app. If active Memory, folders, open Tasks, active topics, active Temporary Context, or pending candidates or proposals still reference the Project, removal is rejected and the blocking items are listed. Projects never referenced by any record are deleted. Projects referenced by historical records are archived and hidden from the default list. Archived Project names cannot be reused.

</details>

Task cards are delivered only to sessions belonging to that Task's Project.

## Topics

A topic groups rules needed only during a specific kind of work. It has a name, a one-sentence trigger, a Project, and optionally an action and a source. At session start, only a single line such as `difficulty (9 rules): Before changing difficulty levers or win rates` is delivered, and the agent reads the rules with `memory_list(topic=...)` when starting that work.

<details>
<summary>Creating topics, configuring source and action, and adding rules</summary>

~~~bash
mashu topic
mashu topic --add difficulty --project enrai --trigger "Before changing difficulty levers or win rates"
mashu topic --edit difficulty --source "Projects/Enrai/Difficulty.md#Levers"
mashu topic --edit delegation --action delegate
mashu topic show difficulty

mashu remember "Do not change ship stats to set difficulty" --topic difficulty
mashu deliver 1a2b3c4d topic --topic difficulty
~~~

To remove a different topic with no active rules, use the following command.

~~~bash
mashu topic --remove old-settings
~~~

</details>

Use `project` delivery for rules that apply to all work in a Project, and `topic` delivery for rules needed only during a subset of that work. When rules must be seen right before a specific operation, bind an action to the topic and use the [PreToolUse hook](setup.md#showing-rules-before-specific-actions-with-the-pretooluse-hook). Only one topic can be bound to a given action, and actions can only be set by editing an existing topic.

`--remove` works only on topics with no active rules. Topics never referenced anywhere are deleted. Topics referenced by retired rules or proposals are archived to preserve history and hidden from the list. Users create topics. Agents may create a topic only when adding or moving a rule under an explicit user instruction.

### Topic source

`source` points to the longer document summarized by a topic's rules. Write it as a path relative to the root of an Obsidian vault or repository, with an optional `#heading` fragment. Absolute paths, paths starting with `~`, and paths traversing out with `..` are rejected.

`knowledge_read` reads note bodies. It accepts the same relative path as `source`, allows omitting `.md`, and returns only the matching section when `#heading` is present. `knowledge_search` returns relative paths of notes whose path or body contains the query term. Set one environment variable to choose the knowledge store.

| Store | Setting | How it reads |
|---|---|---|
| Local vault | `MASHU_VAULT_ROOT` | Reads files under that directory |
| Google Drive folder | `MASHU_DRIVE_FOLDER_ID` | Reads only under that folder using the server's attached service account. Works only in environments that can obtain tokens from a metadata server, such as Cloud Run |

<details>
<summary>Path resolution and precedence details</summary>

Only the `MASHU_VAULT_ROOT` environment variable holds the vault path. It is not stored in the database. When `MASHU_VAULT_ROOT` is set and the first path component of `source` exists directly inside the vault, `memory_list(topic=...)` returns the absolute `source_path` and boolean `source_exists` alongside `source`. Bootstrap headings never include `source`.

If both `MASHU_VAULT_ROOT` and `MASHU_DRIVE_FOLDER_ID` are set, Google Drive takes precedence. For a vault synced to Google Drive, passing the folder ID of the vault root lets the same `source` paths resolve as they do locally. Because the service account sees only folders shared with it by the user, sharing defines the readable scope. Both stores are read-only and never modified.

</details>

## Projects and Tasks

When work moves across multiple CLIs, current progress and design rationale scatter across git history, repository docs, Obsidian, and past conversations. Put the information needed to resume in the next session into a Task.

Every Task belongs to a Project. Create a Task only for work spanning multiple sessions, not for a single request or one step of a larger piece of work.

~~~bash
mashu project --add website --folder ~/work/website

mashu task list                   # Use --dormant or --closed to switch state
mashu task show 1a2b3c4d
mashu task create "Add CLI help" --project mashu --goal "Every command explains itself"
mashu task touch 1a2b3c4d
~~~

To connect a new repository to Mashu, create a Project in the desktop app's Work view. Selecting a folder in the creation form fills in the name from the folder name, and saving registers both the Project and its folder mapping in a single transaction. Folders can be added or removed later from the Project view. Both creation and folder addition reject any folder already assigned to another Project or to Ignored (no project) rather than overwriting it, so remove it from the old entry first. Tasks belonging to an archived Project cannot be reopened. Folder inputs across all screens support the system folder picker as well as typing paths starting with `~`.

When `--project` (`project`) is omitted in `mashu task create` or MCP `task_create`, Mashu assigns the Task to the Project mapped to the current working directory.

A Task's Current State consists of `goal`, `approach`, `status`, `phase`, `open questions`, `blockers`, and `next actions`. In the Work view, Phase can be set to Not started, Working, Verifying, Waiting on user, Waiting on others, Blocked, or left Unset.

A Task passes three things to the next session. These are Current State, user rulings, and artifacts (locations of external outputs). A ruling is a decision the user made about the work, and an agent cannot record one without quoting the user's words. Withdrawing a ruling also requires the user's words about that ruling. Record experiments, findings, measurements, and rejected alternatives in project documents and point to them with artifacts. Historical agent attempts and decisions remain stored and readable via `mashu task show` and the GUI, but are not returned to agents. Close checkpoints are preserved separately as history.

- An open Task becomes dormant after 14 days without activity and drops out of bootstrap. Running `mashu task touch` extends the lease and makes it active again. Clicking Pause in the desktop app expires the lease immediately to make it dormant.
- The user can create, touch, close, reopen, and edit Current State of Tasks from the CLI, TUI, and desktop app.
- Agents write Current State and history through MCP.
