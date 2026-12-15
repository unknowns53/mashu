# Connecting agents and setup

English | [日本語](setup.ja.md)

[README](../README.md) | [Usage](usage.md) | [Reference](reference.md) | [Development](development.md)

## Contents

- [Registering the MCP server](#registering-the-mcp-server)
- [Automating startup delivery with the SessionStart hook](#automating-startup-delivery-with-the-sessionstart-hook)
- [Showing rules before specific actions with the PreToolUse hook](#showing-rules-before-specific-actions-with-the-pretooluse-hook)
- [Delivering to Hermes Agent Discord conversations](#delivering-to-hermes-agent-discord-conversations)
- [Connecting remotely](#connecting-remotely)

## Registering the MCP server

Mashu runs as a stdio MCP server. Use this command to register it with Claude Code.

~~~bash
claude mcp add mashu \
  --scope user \
  --env MASHU_DATABASE_URL=dbname=mashu \
  -- /path/to/mashu/.venv/bin/mashu serve --agent claude
~~~

Set the agent name with `serve --agent` or the `MASHU_AGENT` environment variable. For other MCP clients such as Codex, register `mashu serve` as a stdio server in the same way.

### Windows registration

On Windows, use `python.exe` from the same directory as `mashu.exe` and pass `-m mashu`.

~~~powershell
claude mcp add mashu `
  --scope user `
  --env MASHU_DATABASE_URL=dbname=mashu `
  -- C:\path\to\mashu\.venv\Scripts\python.exe -m mashu serve --agent claude
~~~

`uv sync` recreates `.venv\Scripts\mashu.exe` whenever the Mashu version changes. Because Windows cannot delete or rename a running `mashu.exe`, running the MCP server via `mashu.exe` blocks updates until the session closes. `python.exe` is not recreated unless the Python version changes, so updates work while sessions stay open.

## Automating startup delivery with the SessionStart hook

Registering `tools/sessionstart_guard.py` as a SessionStart hook delivers bootstrap contents when a session starts or resumes. After compaction (context summarization), it re-delivers what compaction dropped, along with the rules for any topics the session read before compaction and any topics shown by the PreToolUse hook.

~~~json
{
  "hooks": {
    "SessionStart": [
      {
        "matcher": "startup|resume|compact",
        "hooks": [
          {
            "type": "command",
            "command": "/path/to/mashu/tools/sessionstart_guard.py"
          }
        ]
      }
    ]
  }
}
~~~

<details>
<summary>Setup for clients without hooks (AGENTS.md / CLAUDE.md)</summary>

If your client has no hooks, add these lines to `AGENTS.md` or `CLAUDE.md` so the agent calls `session_bootstrap`.

~~~markdown
# Mashu (external memory)

- In sessions connected to Mashu MCP, call session_bootstrap once at startup. Skip if the SessionStart hook has already delivered it.
~~~

</details>

## Showing rules before specific actions with the PreToolUse hook

Registering `tools/pretooluse_guard.py` as a PreToolUse hook delivers the rules of any topic bound to an action (see [Topics](usage.md#topics)) as `additionalContext` on matching tool calls. It does not block the call. It delivers once on the first matching call and once after each compaction. If post-compaction re-delivery already included that topic's rules, the hook skips delivering them again after that compaction. When the topic has a source, a single `Source: ...` line follows the rules.

Calls to `Task`, `Agent`, and `SendMessage` are handled as the built-in `delegate` action.

<details>
<summary>PreToolUse hook configuration and .mashu-guard-actions format</summary>

~~~json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Task|Agent|SendMessage|Bash",
        "hooks": [
          {
            "type": "command",
            "command": "/path/to/mashu/tools/pretooluse_guard.py"
          }
        ]
      }
    ]
  }
}
~~~

Rules that map non-built-in tools or Bash commands to an action vary per environment and live outside the repository. The default file is `.mashu-guard-actions`, and `MASHU_GUARD_ACTIONS` overrides its path. Each line holds one rule with `action name`, `subject`, and `pattern` in that order. When `subject` is `tool`, the pattern matches the entire tool name. Because the hook only runs for tools listed in `matcher`, add any tool name matched by a `tool` rule to `matcher` above as well (for example, `Task|Agent|SendMessage|Bash|mcp__some-server__start_task`). When `subject` is `command`, the pattern is matched as a regular expression against the Bash command. Malformed lines are ignored individually.

~~~text
delegate tool mcp__some-server__start_task
remote-shell command \b(cluster-wrapper|scheduler-cmd)\b
~~~

</details>

## Delivering to Hermes Agent Discord conversations

Hermes starts MCP servers outside any Project directory and wraps MCP return values as untrusted data. Installing `tools/hermes_plugin` as a Hermes plugin injects bootstrap contents into `pre_llm_call` context on the first turn of a Discord conversation and on the first turn after compression replaces history with a summary.

Link `plugins/mashu` under the Hermes home directory as a junction (Windows) or symlink to `tools/hermes_plugin`, and add `mashu` to `plugins.enabled` in `config.yaml`.

<details>
<summary>Mapping channels to Projects (mashu-channels.json)</summary>

Bind Projects to thread or channel IDs in `mashu-channels.json` under the Hermes home directory. Lookup checks thread, parent channel, and channel in that order. If none match, bootstrap is delivered without a Project. The mapping file is re-read on every turn, so edits require no restart.

~~~json
{"123456789012345678": "des"}
~~~

</details>

## Connecting remotely

Cloud-hosted agents cannot spawn a local `mashu serve` over stdio and can reach external hosts only over HTTPS. `mashu serve --http` serves the same tools over Streamable HTTP at `/mcp`. Place the database on a network-accessible PostgreSQL instance with `pg_trgm` available so Mac, Windows, and cloud sessions all read and write the same database.

Clients can authenticate with OAuth or a fixed bearer token.

| Method | Clients | Configuration |
|---|---|---|
| OAuth | claude.ai custom connectors, Claude Code via `claude mcp add --transport http` | `MASHU_LOGIN_PASSWORD`. During sign-in, a Mashu page opens and approves the request with this password |
| Fixed bearer token | Clients that can send custom headers, such as Claude Code `.mcp.json` | `MASHU_HTTP_TOKEN` (32 or more characters). Sent as `Authorization: Bearer <token>` |

OAuth client registrations, authorization codes, access tokens, and refresh tokens are all values signed with `MASHU_AUTH_SECRET`. The server stores only hashes of exchanged authorization codes (in the `oauth_code_used` table) to reject a second exchange of the same code. Sign-ins survive restarts and scale-to-zero. Changing `MASHU_AUTH_SECRET` signs out all clients. Individual refresh tokens cannot be revoked. Allowed redirect URIs are limited to `https://claude.ai/api/mcp/auth_callback` and loopback (`localhost`, `127.0.0.1`).

### Setup steps

1. Prepare the database. Create an empty database on a provider such as Neon or Supabase and run `MASHU_DATABASE_URL='<connection string>' uv run mashu admin migrate` locally. To migrate an existing local database, export it with `pg_dump -Fc mashu > mashu.dump` and load it into the empty database with `pg_restore --no-owner --no-acl -d '<connection string>' mashu.dump`. When updating a running server to a newer release, apply the same `mashu admin migrate` locally first.
2. Deploy the server. The repository `Dockerfile` starts `mashu serve --http` on port 8080. On Cloud Run, deploy with `gcloud run deploy mashu --source . --region asia-northeast1 --allow-unauthenticated` and configure the environment variables. Set `MASHU_PUBLIC_URL` to the assigned URL without a trailing `/mcp`. Because `.git-banned-patterns` is excluded from the image (via `.dockerignore`), mount the banned-patterns file as a secret file and point `MASHU_BANNED_PATTERNS` to its path. Without it, writes containing real names or home paths pass unchecked.
3. To read knowledge from Google Drive, share the vault folder as Viewer with the Cloud Run service account email (`gcloud run services describe mashu --region <region> --format 'value(spec.template.spec.serviceAccountName)'`, or the default Compute Engine service account if empty). Enable the Google Drive API in the project (`gcloud services enable drive.googleapis.com`) and set `MASHU_DRIVE_FOLDER_ID` to the ID at the end of the folder URL. Do not create a key file.
4. Register the client. In claude.ai, open Settings > Connectors, choose Add custom connector, and enter `<MASHU_PUBLIC_URL>/mcp`. In Claude Code, place the configuration below in the repository `.mcp.json` and supply the token through an environment variable. In cloud Claude Code, pass `MASHU_HTTP_TOKEN` in the environment settings and allow the server's host in network permissions.
5. Point local Mac and Windows machines to the same database by writing the new connection string as a single line in `~/.config/mashu/database-url` (`%USERPROFILE%\.config\mashu\database-url` on Windows). The desktop app, hooks, and MCP registrations launch `mashu` with different environment variables, and all of them read this file. Registrations whose `MASHU_DATABASE_URL` is the default `dbname=mashu` also read this file, so they do not need to be re-registered. Any registration that sets a different value takes precedence.
6. If another machine has its own local database, run `mashu admin merge-from 'dbname=mashu host=localhost'` on that machine to inspect the counts, then run it again with `--apply` to merge into the shared database. The destination comes from the file created in the previous step. Do not pass `--dsn`, since that exposes the connection string and password in the process list.

<details>
<summary>Example .mcp.json for Claude Code</summary>

~~~json
{
  "mcpServers": {
    "mashu": {
      "type": "http",
      "url": "https://<MASHU_PUBLIC_URL host>/mcp",
      "headers": { "Authorization": "Bearer ${MASHU_HTTP_TOKEN}" }
    }
  }
}
~~~

</details>

### Environment variables for remote access

| Variable | Purpose |
|---|---|
| `MASHU_DATABASE_URL` | Connection string for the shared database |
| `MASHU_PUBLIC_URL` | External URL of the server. Must use `https` |
| `MASHU_AUTH_SECRET` | Signing key. Random value of at least 32 bytes (for example, `openssl rand -hex 32`) |
| `MASHU_LOGIN_PASSWORD` | Password that approves OAuth sign-ins |
| `MASHU_HTTP_TOKEN` | Fixed bearer token. Leave unset if unused |
| `MASHU_AGENT` | Agent name recorded on writes. Defaults to `claude@cloud` in `Dockerfile` |
| `MASHU_BANNED_PATTERNS` | Path to the banned-patterns file, pointing to the mounted secret |

### Notes on remote use

Writes are recorded under `MASHU_AGENT`, so including the machine name in local `serve --agent` values (such as `claude@mac` or `codex@win`) makes it easy to see which machine recorded an entry.

Because a remote server does not start inside a Project folder, the Project cannot be inferred from the working directory. The agent passes the project name via `session_bootstrap(project=...)` and passes `project` to `task_create`. SessionStart and PreToolUse hooks are local processes and do not run in remote-only sessions. Because the remote server cannot distinguish individual conversations, it does not track whether a session read a topic, and delivery-failure breakdowns for `pain_report` count those as unknown. The limits embedded in tool descriptions remain whatever values were read when the server started. Add the hookless-client instruction from [Automating startup delivery with the SessionStart hook](#automating-startup-delivery-with-the-sessionstart-hook) to `CLAUDE.md`.
