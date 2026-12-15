# Agent への接続と導入設定

[English](setup.md) | 日本語

[README](../README.ja.md) | [使い方](usage.ja.md) | [リファレンス](reference.ja.md) | [開発](development.ja.md)

## 目次

- [MCP server を登録する](#mcp-server-を登録する)
- [SessionStart hook で開始時の配信を自動化する](#sessionstart-hook-で開始時の配信を自動化する)
- [PreToolUse hook で特定操作の前に規則を示す](#pretooluse-hook-で特定操作の前に規則を示す)
- [Hermes Agent の Discord の会話に配信する](#hermes-agent-の-discord-の会話に配信する)
- [リモートから接続する](#リモートから接続する)

## MCP server を登録する

Mashu は stdio の MCP server として動作する。Claude Code には以下のように登録する。

~~~bash
claude mcp add mashu \
  --scope user \
  --env MASHU_DATABASE_URL=dbname=mashu \
  -- /path/to/mashu/.venv/bin/mashu serve --agent claude
~~~

agent の名前は `serve` の `--agent` または環境変数 `MASHU_AGENT` で指定する。Codex など別の MCP client でも、同様に `mashu serve` を stdio server として登録する。

### Windows の登録

Windows では、`mashu.exe` ではなく同じフォルダの `python.exe` に `-m mashu` を渡して登録する。

~~~powershell
claude mcp add mashu `
  --scope user `
  --env MASHU_DATABASE_URL=dbname=mashu `
  -- C:\path\to\mashu\.venv\Scripts\python.exe -m mashu serve --agent claude
~~~

`uv sync` は mashu のバージョンが変わるたびに `.venv\Scripts\mashu.exe` を再作成する。Windows では実行中の `mashu.exe` を削除も改名もできないため、MCP server が `mashu.exe` で動作していると、セッションを閉じるまで更新が止まる。`python.exe` は Python の版が変わらない限り再作成されないため、セッションを開いたまま更新できる。

## SessionStart hook で開始時の配信を自動化する

`tools/sessionstart_guard.py` を SessionStart hook に登録すると、セッションの開始時と再開時に bootstrap の内容を配信する。compaction（文脈の要約）の後には、要約で欠落した内容を再度配信する。その際、compaction の前にセッションが読んだ topic と、PreToolUse hook が示した topic の規則も添える。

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
<summary>hook の無い client での設定（AGENTS.md / CLAUDE.md）</summary>

hook の無い client では、`AGENTS.md` または `CLAUDE.md` に以下の行を記載し、agent に `session_bootstrap` を呼ばせる。

~~~markdown
# Mashu（外部記憶）

- Mashu MCP が接続されているセッションでは、開始時に一度 session_bootstrap を呼ぶ。SessionStart hook が既に配信していれば不要
~~~

</details>

## PreToolUse hook で特定操作の前に規則を示す

`tools/pretooluse_guard.py` を PreToolUse hook に登録すると、action を結びつけた topic（[Topic](usage.ja.md#topic) を参照）の規則を、その action に該当する tool call に `additionalContext` として配信する。呼び出しは止めない。初回の呼び出しと、compaction 後にそれぞれ 1 回ずつ配信する。compaction 後の再配信がその topic の規則を既に含んでいれば、その compaction の後には配信しない。topic に source があれば、規則の後に `Source: ...` の一行で原典を示す。

Task、Agent、SendMessage の呼び出しは、組み込みの `delegate` action として扱う。

<details>
<summary>PreToolUse hook の設定例と .mashu-guard-actions の書式</summary>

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

組み込み以外の tool や、Bash のコマンドから action を判定する規則は、環境ごとに異なるためリポジトリ外に配置する。既定のファイルは `.mashu-guard-actions` で、別の場所を使用する場合は `MASHU_GUARD_ACTIONS` で指定する。一行に一つの規則を `action 名`、`subject`、`式` の順に記入する。subject が `tool` なら tool の名前全体と照合する。hook はその tool の呼び出しでしか起動しないため、`tool` 規則で照合する tool の名前は上の `matcher` にも追加する（例: `Task|Agent|SendMessage|Bash|mcp__some-server__start_task`）。subject が `command` なら正規表現として Bash のコマンドと照合する。書式が壊れた行は、その行のみ無視される。

~~~text
delegate tool mcp__some-server__start_task
remote-shell command \b(cluster-wrapper|scheduler-cmd)\b
~~~

</details>

## Hermes Agent の Discord の会話に配信する

Hermes は MCP server をどの Project のフォルダでもない場所で起動し、MCP の返り値を従わないデータとして包む。`tools/hermes_plugin` を Hermes の plugin として導入すると、Discord の会話の最初のターンと、圧縮で要約に置き換わった後のターンに、bootstrap の内容を `pre_llm_call` の文脈として差し込む。

Hermes のホームの `plugins/mashu` をこのフォルダへの junction（Windows）または symlink にして、`config.yaml` の `plugins.enabled` に `mashu` を追加する。

<details>
<summary>チャンネルと Project の対応設定（mashu-channels.json）</summary>

Project は、Hermes のホームの `mashu-channels.json` で、スレッドまたはチャンネルの ID に結びつける。スレッド、親チャンネル、チャンネルの順に引き、いずれにも該当しなければ Project の無い bootstrap を配信する。対応表は毎ターン読み直すため、書き換えに再起動は不要である。

~~~json
{"123456789012345678": "des"}
~~~

</details>

## リモートから接続する

クラウドで動作する agent は、手元の `mashu serve` を stdio で起動できず、外部通信も HTTPS のみに限られる。`mashu serve --http` は同じ tool を Streamable HTTP の `/mcp` で提供する。DB をネットワーク越しに利用できる PostgreSQL（pg_trgm が利用可能なもの）に置き、Mac、Windows、クラウドのすべてがその一つの DB を読み書きする。

接続は以下の二通りで認証する。

| 方式 | 使用する client | 設定 |
|---|---|---|
| OAuth | claude.ai のカスタムコネクタ、Claude Code の `claude mcp add --transport http` | `MASHU_LOGIN_PASSWORD`。サインインの途中で Mashu のページが開き、このパスワードで承認する |
| 固定の bearer token | Claude Code の `.mcp.json` など、ヘッダーを送れる client | `MASHU_HTTP_TOKEN`（32 文字以上）。`Authorization: Bearer <token>` で送信する |

OAuth のクライアント登録、認可コード、access token、refresh token は、いずれも `MASHU_AUTH_SECRET` で署名した値である。サーバーが保存するのは交換済みの認可コードの hash（`oauth_code_used` 表）のみで、同じ認可コードの二度目の交換を拒否する。再起動しても、インスタンスが 0 台に縮んでもサインインは切れない。`MASHU_AUTH_SECRET` を変更すると、すべての client がサインインし直しになる。refresh token を一つずつ失効させる手段は無い。登録できる戻り先は claude.ai の `https://claude.ai/api/mcp/auth_callback` と、loopback（`localhost`、`127.0.0.1`）のみである。

### 導入手順

1. DB を用意する。Neon や Supabase などで空の DB を作成し、手元から `MASHU_DATABASE_URL='<接続文字列>' uv run mashu admin migrate` を実行する。手元の DB を移す場合は、`pg_dump -Fc mashu > mashu.dump` で書き出し、空の DB に `pg_restore --no-owner --no-acl -d '<接続文字列>' mashu.dump` で戻す。稼働中のサーバーを新しい版に更新するときも、先に手元から同じ `mashu admin migrate` を適用する
2. サーバーを配置する。リポジトリの `Dockerfile` は 8080 番で `mashu serve --http` を起動する。Cloud Run の場合は `gcloud run deploy mashu --source . --region asia-northeast1 --allow-unauthenticated` で配置し、環境変数を設定する。`MASHU_PUBLIC_URL` は払い出された URL（末尾に `/mcp` を付けない）。`.git-banned-patterns` はイメージに含まれない（`.dockerignore` で除外している）ため、禁止パターンのファイルを secret としてファイルで mount し、その場所を `MASHU_BANNED_PATTERNS` に設定する。設定しない場合、本名やホームのパスを含む書き込みも検査されずに通る
3. ナレッジを Google ドライブから読ませる場合は、Cloud Run のサービスアカウントのメールアドレス（`gcloud run services describe mashu --region <リージョン> --format 'value(spec.template.spec.serviceAccountName)'`、空なら Compute Engine の既定のアカウント）に、vault のフォルダを閲覧者として共有する。プロジェクトで Google Drive API を有効にし（`gcloud services enable drive.googleapis.com`）、フォルダの URL の末尾の ID を `MASHU_DRIVE_FOLDER_ID` に設定する。鍵ファイルは作成しない
4. client を登録する。claude.ai では設定のコネクタから「カスタムコネクタを追加」を選び、`<MASHU_PUBLIC_URL>/mcp` を入力する。Claude Code ではリポジトリの `.mcp.json` に下の設定を置き、token を環境変数で渡す。クラウドの Claude Code では、環境の設定で `MASHU_HTTP_TOKEN` を渡し、ネットワークの許可にサーバーのホストを追加する
5. 手元の Mac と Windows も同じ DB を参照するように、`~/.config/mashu/database-url`（Windows では `%USERPROFILE%\.config\mashu\database-url`）に新しい DB の接続文字列を一行で記載する。デスクトップアプリ、hook、MCP の登録はそれぞれ別の環境変数で mashu を起動するが、このファイルはすべてが読む。`MASHU_DATABASE_URL` が既定と同じ `dbname=mashu` の登録もこのファイルを読むため、登録し直す必要は無い。それ以外の値を設定している登録は、そちらが優先される
6. 別のマシンが独自の DB を持っている場合は、そのマシンで `mashu admin merge-from 'dbname=mashu host=localhost'` を実行して移行件数を確認し、`--apply` を付けて共有 DB へ移行する。移行先は前の手順のファイルで決まる。`--dsn` で渡すと接続文字列がパスワードごとプロセス一覧に出るため、使用しない

<details>
<summary>Claude Code 用 .mcp.json の設定例</summary>

~~~json
{
  "mcpServers": {
    "mashu": {
      "type": "http",
      "url": "https://<MASHU_PUBLIC_URL のホスト>/mcp",
      "headers": { "Authorization": "Bearer ${MASHU_HTTP_TOKEN}" }
    }
  }
}
~~~

</details>

### リモート接続の環境変数

| 変数 | 内容 |
|---|---|
| `MASHU_DATABASE_URL` | 共有する DB の接続文字列 |
| `MASHU_PUBLIC_URL` | サーバーの外から見た URL。https でなければならない |
| `MASHU_AUTH_SECRET` | 署名の鍵。32 バイト以上のランダムな値（`openssl rand -hex 32` など） |
| `MASHU_LOGIN_PASSWORD` | OAuth のサインインを承認するパスワード |
| `MASHU_HTTP_TOKEN` | 固定の bearer token。使用しない場合は設定しない |
| `MASHU_AGENT` | 書き込みの記録に残る名前。`Dockerfile` の既定は `claude@cloud` |
| `MASHU_BANNED_PATTERNS` | 禁止パターンのファイルの場所。mount した secret のパス |

### リモート利用時の注意点

書き込みは `MASHU_AGENT` の名前で記録されるため、手元の `serve --agent` も `claude@mac`、`codex@win` のようにマシン名を含めると、どのマシンからの記録か区別できる。

リモートのサーバーは Project のフォルダで起動しないため、Project はフォルダから決まらない。agent は `session_bootstrap(project=...)` で名前を渡し、`task_create` にも `project` を渡す。SessionStart hook と PreToolUse hook は手元のプロセスであるため、リモートのみで使用するセッションでは動作しない。リモートのサーバーは会話を区別できないため、セッションが topic を読んだかどうかは記録せず、`pain_report` の配信失敗の内訳では不明に数える。tool の説明に載る上限の数値は、サーバー起動時の値のままになる。`CLAUDE.md` に [SessionStart hook](#sessionstart-hook-で開始時の配信を自動化する) の節にある hook の無い client 向けの行を記載する。
