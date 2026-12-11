# Mashu（摩周）

Mashu は、Claude Code や Codex など複数の AI agent が共有する外部記憶である。記録するのは、忘れたことで実際に損害が出たルールのみに限定し、「あとで役に立ちそう」「念のため残しておきたい」という理由では保存しない。記録すべき情報を推測して溜め込む一般的なメモリとは異なり、いわば実害を伴った「失敗記録集」である。

基本理念は CLAUDE.md や AGENTS.md と同じく、新規セッションに何が重要であるかを伝達することである。Mashu は、実害から生起する指示を複数の CLI が共有できる形で管理するもので、指示ファイルには無い以下の仕組みを持つ。

- 承認プロセス  
実害の証拠が無いものは候補にならず、agent が出した案は User が承認するまで有効にならない。
- 配信先の選択  
全セッション・特定ディレクトリ・特定の作業中といった三段階で、必要なセッションにのみ配信する。
- 出所と履歴  
規則の改訂、誰がどの指示で承認したか、遵守しなかった記録を append-only で残し、後から書き換えさせない。
- 作業状態の引き継ぎ  
セッションをまたぐ作業の現在地、User がその作業について決定したこと、成果物の場所を Task として次のセッションに渡す。

長い本文は持たない。ドメイン知識、要件定義、設計案などは、たとえば Obsidian の vault やリポジトリを原典とし、Mashu はその場所を指す。ノートの本文は DB に写さず、agent が求めたときに原典から読んで返す（[topic の原典](#topic-の原典source)を参照）。

Memory、pain、review、配信の仕様は [docs/memory.md](docs/memory.md)、Project State の仕様は [docs/project-state.md](docs/project-state.md) に記載する。

## Mashu が持つ記録

| 種類 | 中身 | 新規セッションへの配信 | 寿命 |
|---|---|---|---|
| Memory | 遵守する規則。既定で上限 120 字 | セッション開始時か、特定作業の開始時に配信される | User が廃止（retire）するまで |
| Task | 複数のセッションにまたがる作業の現在地、User の裁定（ruling）、成果物の場所 | 名前と goal と status だけの簡潔な card が配信され、全文は agent が `task_get` で読む | User が終了（close）するまで。14 日活動が無いと休止（dormant）になり、配信されなくなる |
| Temporary Context | 期限付きの条件 | User が登録したものだけが開始時に配信される | 最長 14 日 |
| Ledger | agent が忘れたことによる事故の記録 | 配信されない | 追記のみで、永久 |

Task は Project にまとめる。仕様書では、この二つを合わせて Project State と呼ぶ。

## 規則が Memory になるまで

Memory の総量を小さく保つことが、本プロジェクト設計の意義の一つである。総量が小さいから全量を配信でき、「読むべきときに読まれない」問題を低減する。一方、届いた規則を agent が守らない失敗は残る。Mashu はそれを `violated_memory_id` で記録して数え、守らせたい規則は hook や validator のようなコードの強制へ移すことを先に考える。そのため、Memory ができる経路を次の三つに限定している。

1. agent が事故を報告する。誤った作業が実行されたとき、agent は `pain_report` で、何が起きたかと、防ぐための規則を Ledger に書く。規則がまだ無ければ candidate（採用を待つ候補）ができ、User が review で採用か却下を決定する。
2. User が会話の中で「覚えて」と言う。agent は `memory_admit` に本文と指示の原文を渡す。既定では candidate ができるだけで、User が review で採用するまで Memory にはならない。agent が引いた原文と会話の参照は、candidate の根拠として review に表示される。デスクトップアプリの設定の「エージェントの承認」、TUI の Settings の General、`mashu approval on` のどれかでオンにすると、agent はその場で Memory にする。CLI でオンにするには端末での確認が要るので、agent が自分のシェルから打ってもオンにはならない。
3. User が直接登録する。CLI の `mashu remember`、デスクトップアプリ、TUI のどれかで登録すると、review を経由せずに Memory になる。

`pain_report` が candidate を作らないケースもある。一つは、規則が既に届いていたのに遵守しなかった場合である。agent はその Memory を `violated_memory_id` で指し、Mashu はこれを配信の失敗の疑いとして記録する。もう一つは、Task の記録や、CLAUDE.md、skill に書いてあったのに使われなかった場合である。agent はその場所を `ignored_task_id` か `ignored_source` で指し、Mashu は新しい規則を作らずに件数だけを数える。件数は `mashu status` の `unused` の行に出る。いずれの場合も、規則の配信方法に問題があると考える。

既にある Memory の廃止、置換、復帰、配信先の移動は、User の明示的な指示があれば agent がその場で適用する。agent が自分で考えた変更は変更案（proposal）として置き、User が review で適用か却下を決定する。

## 導入

### 必要なもの

- PostgreSQL と、その標準の拡張 pg_trgm。PostgreSQL 17 で動作確認済。類似判定には pg_trgm を利用。
- Python 3.11 以上
- [uv](https://docs.astral.sh/uv/)
- git

### デスクトップアプリから導入

GitHub Release には、正式版ごとに Mac（Apple silicon）用の `Mashu_aarch64.app.tar.gz` と、Windows 用のインストーラ `Mashu_<版>_x64-setup.exe` を用意している。Mac の配布物は、展開すると `Mashu.app` になる。

Apple と Microsoft について、現時点では未署名である。Mac では、初回に「開発元を確認できない」と表示されるので、システム設定の「プライバシーとセキュリティ」で「このまま開く」をクリックする。Windows では、SmartScreen の警告から実行を許可する。

初回起動時、本アプリは Mashu の本体を検索する。見つからなければ、インストールされている場所を指定するか、アプリにインストールさせるかを選ぶ画面が表示される。インストールさせる場合、アプリは git、uv、PostgreSQL が揃っていて PostgreSQL が動作しているか確認し、不足しているものと導入方法を示す。揃っていれば、空のフォルダに最新の正式版を clone し、`uv sync --extra mcp`、DB `mashu` の作成、`mashu admin migrate`（DB のスキーマを最新にする SQL の適用）を順に実行する。

agent への接続（MCP server と hook の登録）は、各ツールの設定ファイルを書き換えるので、アプリでは実行しない。[Agent に接続](#agent-に接続) の手順で設定する。

### コマンドラインから導入

PostgreSQL が動作している状態で、clone したディレクトリで次を実行する。

~~~bash
uv sync --extra mcp
createdb mashu
uv run mashu admin migrate
~~~

接続先の既定値は `dbname=mashu` である。別の PostgreSQL を使用する場合は `MASHU_DATABASE_URL` を設定する。`mashu` をどのディレクトリからでも呼べるようにするには、仮想環境の実行ファイルへ symlink を設定する。

~~~bash
export MASHU_DATABASE_URL='dbname=mashu host=localhost'
ln -s /path/to/mashu/.venv/bin/mashu ~/.local/bin/mashu
~~~

以下のコマンドで導入されたことを確認する。`mashu status` の先頭に未適用の migration が出たら、`mashu admin migrate` を実行する。`mashu bootstrap` は、今のディレクトリで開くセッションに配信される内容と、その token 数を表示する。

~~~bash
mashu status
mashu bootstrap
mashu --version
~~~

## Agent に接続

### MCP server を登録する

Mashu は stdio の MCP server として動作する。Claude Code には次のように登録する。

~~~bash
claude mcp add mashu \
  --scope user \
  --env MASHU_DATABASE_URL=dbname=mashu \
  -- /path/to/mashu/.venv/bin/mashu serve --agent claude
~~~

agent の名前は `serve` の `--agent` か、環境変数 `MASHU_AGENT` で指定する。Codex など別の MCP client でも、同じように `mashu serve` を stdio server として登録する。

Windows では、`mashu.exe` ではなく同じフォルダの `python.exe` に `-m mashu` を渡して登録する。

~~~powershell
claude mcp add mashu `
  --scope user `
  --env MASHU_DATABASE_URL=dbname=mashu `
  -- C:\path\to\mashu\.venv\Scripts\python.exe -m mashu serve --agent claude
~~~

`uv sync` は mashu のバージョンが変わるたびに `.venv\Scripts\mashu.exe` を作り直す。Windows では動いている `mashu.exe` を削除も改名もできないので、MCP server が `mashu.exe` で動いていると、セッションを閉じるまで更新が止まる。`python.exe` は Python の版が変わらない限り作り直されないので、セッションを開いたまま更新できる。

### SessionStart hook で開始時の配信を自動化する

`tools/sessionstart_guard.py` を SessionStart hook に登録すると、セッションの開始時と再開時に bootstrap の内容を配信する。compaction（文脈の要約）の後には、要約で欠落した内容をもう一度配信する。そのとき、compaction の前にセッションが読んだ topic と、PreToolUse hook が示した topic の規則も添える。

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

hook の無い client では、AGENTS.md か CLAUDE.md に次の行を置き、agent に `session_bootstrap` を呼ばせる。

~~~markdown
# Mashu（外部記憶）

- Mashu MCP が接続されているセッションでは、開始時に一度 session_bootstrap を呼ぶ。SessionStart hook が既に配信していれば不要
~~~

### Hermes Agent の Discord の会話に配信する

Hermes は MCP server をどの Project のフォルダでもない場所で起動し、MCP の返り値を従わないデータとして包む。`tools/hermes_plugin` を Hermes の plugin として入れると、Discord の会話の最初のターンと、圧縮で要約に置き換わった後のターンに、bootstrap の内容を `pre_llm_call` の文脈として差し込む。Hermes のホームの `plugins/mashu` をこのフォルダへの junction（Windows）か symlink にして、`config.yaml` の `plugins.enabled` に `mashu` を加える。

Project は、Hermes のホームの `mashu-channels.json` で、スレッドかチャンネルの ID に結びつける。スレッド、親チャンネル、チャンネルの順に引き、どれにも当たらなければ Project の無い bootstrap を配信する。表は毎ターン読み直すので、書き換えに再起動は要らない。

~~~json
{"123456789012345678": "des"}
~~~

### PreToolUse hook で特定操作の前に規則を示す

`tools/pretooluse_guard.py` を PreToolUse hook に登録すると、action を結びつけた topic（[Topic](#topic) を参照）の規則を、その action に当たる tool call に `additionalContext` として配信する。呼び出しは止めない。初回の呼び出しと、compaction 後にそれぞれ 1 回ずつ配信する。compaction 後の再配信がその topic の規則を既に含んでいれば、その compaction の後には配信しない。topic に source があれば、規則の後に `Source: ...` の一行で原典を示す。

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

Task、Agent、SendMessage の呼び出しは、組み込みの `delegate` action として扱う。それ以外の tool や、Bash のコマンドから action を判定する規則は、インストールごとに違うのでリポジトリ外に配置する。既定のファイルは `.mashu-guard-actions` で、別の場所を使うときは `MASHU_GUARD_ACTIONS` で指定する。一行に一つの規則を `action 名`、`subject`、`式` の順に書く。subject が `tool` なら tool の名前全体と照合し、`command` なら正規表現として Bash のコマンドと照合する。壊れた行は、その行だけ無視される。

~~~text
delegate tool mcp__some-server__start_task
remote-shell command \b(cluster-wrapper|scheduler-cmd)\b
~~~

### リモートから接続する

クラウドで動く agent は、手元の `mashu serve` を stdio で起動できず、外へ出られるのも HTTPS だけである。`mashu serve --http` は同じ tool を Streamable HTTP の `/mcp` で提供する。DB をネットワーク越しに使える PostgreSQL（pg_trgm が使えるもの）に置き、Mac、Windows、クラウドのすべてがその一つの DB を読み書きする。

接続は次の二通りで認証する。

| 方式 | 使う client | 設定 |
|---|---|---|
| OAuth | claude.ai のカスタムコネクタ、Claude Code の `claude mcp add --transport http` | `MASHU_LOGIN_PASSWORD`。サインインの途中で Mashu のページが開き、このパスワードで承認する |
| 固定の bearer token | Claude Code の `.mcp.json` など、ヘッダーを送れる client | `MASHU_HTTP_TOKEN`（32 文字以上）。`Authorization: Bearer <token>` で送る |

OAuth のクライアント登録、認可コード、access token、refresh token は、どれも `MASHU_AUTH_SECRET` で署名した値で、サーバーは何も保存しない。再起動しても、インスタンスが 0 台に縮んでもサインインは切れない。`MASHU_AUTH_SECRET` を変えると、すべての client がサインインし直しになる。refresh token を一つずつ失効させる手段は無い。登録できる戻り先は claude.ai の `https://claude.ai/api/mcp/auth_callback` と、loopback（`localhost`、`127.0.0.1`）だけである。

導入は次の順に行う。

1. DB を用意する。Neon や Supabase などで空の DB を作り、手元から `MASHU_DATABASE_URL='<接続文字列>' uv run mashu admin migrate` を実行する。手元の DB を移すときは、`pg_dump -Fc mashu > mashu.dump` で書き出し、空の DB に `pg_restore --no-owner --no-acl -d '<接続文字列>' mashu.dump` で戻す
2. サーバーを置く。リポジトリの `Dockerfile` は 8080 番で `mashu serve --http` を起動する。Cloud Run なら `gcloud run deploy mashu --source . --region asia-northeast1 --allow-unauthenticated` で置き、環境変数を設定する。`MASHU_PUBLIC_URL` は払い出された URL（末尾に `/mcp` を付けない）
3. ナレッジをドライブに置くときは、プロジェクトで Google Drive API を有効にし（`gcloud services enable drive.googleapis.com`）、vault のフォルダの URL の末尾の ID を `MASHU_DRIVE_FOLDER_ID` に設定する。ドライブに入るアカウントは次のどちらかで、鍵のファイルはどちらも作らない
   - **User 自身のアカウント**（新しいノートも作れる）。Google Cloud コンソールで OAuth 同意画面を作って公開ステータスを「本番環境」にし（「テスト」のままだと refresh token が 7 日で切れる。確認を受けていないアプリの警告は、自分のアカウントなので先へ進んでよい）、OAuth クライアント ID を種類「デスクトップ アプリ」で作る。手元で `MASHU_DRIVE_CLIENT_ID` と `MASHU_DRIVE_CLIENT_SECRET` を環境変数に置いて `mashu admin drive-auth | gcloud secrets create mashu-drive-refresh-token --data-file=-` を実行し、開いたページで承認する。refresh token は標準出力にだけ出るので、画面にもファイルにも残らない。クライアントのシークレットも `printf %s "$MASHU_DRIVE_CLIENT_SECRET" | gcloud secrets create mashu-drive-client-secret --data-file=-` で Secret Manager に置き、Cloud Run のサービスアカウントに二つの secret の `roles/secretmanager.secretAccessor` を付け、`gcloud run services update mashu --region <リージョン> --set-env-vars MASHU_DRIVE_CLIENT_ID=<クライアント ID> --set-secrets MASHU_DRIVE_CLIENT_SECRET=mashu-drive-client-secret:latest,MASHU_DRIVE_REFRESH_TOKEN=mashu-drive-refresh-token:latest` で渡す
   - **Cloud Run のサービスアカウント**（既にあるノートの読み書きだけ）。サービスアカウントのメールアドレス（`gcloud run services describe mashu --region <リージョン> --format 'value(spec.template.spec.serviceAccountName)'`、空なら Compute Engine の既定のアカウント）に、vault のフォルダを共有する。読ませるだけなら閲覧者、`knowledge_write` で書かせるなら編集者にする
4. client を登録する。claude.ai では設定のコネクタから「カスタムコネクタを追加」を選び、`<MASHU_PUBLIC_URL>/mcp` を入れる。Claude Code ではリポジトリの `.mcp.json` に次を置き、token を環境変数で渡す。クラウドの Claude Code では、環境の設定で `MASHU_HTTP_TOKEN` を渡し、ネットワークの許可にサーバーのホストを加える
5. 手元の Mac と Windows も同じ DB を見るように、`~/.config/mashu/database-url`（Windows では `%USERPROFILE%\.config\mashu\database-url`）に新しい DB の接続文字列を一行で書く。デスクトップアプリ、hook、MCP の登録はそれぞれ別の環境変数で mashu を起動するが、このファイルは全部が読む。`MASHU_DATABASE_URL` が既定と同じ `dbname=mashu` の登録もこのファイルを読むので、登録し直さなくてよい。それ以外の値を設定している登録は、そちらが優先される
6. 別のマシンが自分の DB を持っていたら、そのマシンで `mashu admin merge-from 'dbname=mashu host=localhost'` を実行して写す件数を確かめ、`--apply` を付けて共有 DB へ写す。写す先は前の手順のファイルで決まる。`--dsn` で渡すと接続文字列がパスワードごとプロセスの一覧に出るので、使わない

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

| 変数 | 内容 |
|---|---|
| `MASHU_DATABASE_URL` | 共有する DB の接続文字列 |
| `MASHU_PUBLIC_URL` | サーバーの外から見た URL。https でなければならない |
| `MASHU_AUTH_SECRET` | 署名の鍵。32 バイト以上のランダムな値（`openssl rand -hex 32` など） |
| `MASHU_LOGIN_PASSWORD` | OAuth のサインインを承認するパスワード |
| `MASHU_HTTP_TOKEN` | 固定の bearer token。使わないなら設定しない |
| `MASHU_AGENT` | 書き込みの記録に残る名前。`Dockerfile` の既定は `claude@cloud` |

書き込みは `MASHU_AGENT` の名前で記録されるので、手元の `serve --agent` も `claude@mac`、`codex@win` のようにマシンを含めると、どのマシンから来た記録か区別できる。リモートのサーバーは Project のフォルダで起動しないので、Project はフォルダから決まらない。agent は `session_bootstrap(project=...)` で名前を渡し、`task_create` にも `project` を渡す。SessionStart hook と PreToolUse hook は手元のプロセスなので、リモートだけで使うセッションでは動かない。CLAUDE.md に [SessionStart hook](#sessionstart-hook-で開始時の配信を自動化する) の節の行を置く。

## 日々の使い方

### User が操作する三つの画面

人が Mashu を操作する画面は三つあり、いずれも同じ DB を読み書きする。

| 画面 | 起動 | できること |
|---|---|---|
| デスクトップアプリ | トレイに常駐するアプリを開く | TUI と同じ操作をすべてウィンドウの中で行う。review を待つものが増えると OS の通知を出す |
| TUI | 引数なしの `mashu` | review、Memory と Task の閲覧と編集、設定 |
| ブラウザの一覧 | `mashu gui` | Memory、Task、review 候補の閲覧のみ |

デスクトップアプリは、左のナビゲーションから四つの画面を開く。

| 画面 | できること |
|---|---|
| 判断待ち（Inbox） | candidate、Memory change proposal、close の提案を一覧に並べる。candidate の採用、却下、保留と文面の編集、proposal の適用、却下、取り下げ、close の提案の受け入れ。topic へ採用するときは、その場で新しい topic を作成できる |
| メモリ（Memory） | active と retired の Memory、Temporary Context、Topic、痛みの記録（Ledger）の一覧と検索。痛みの記録はここから新しく記録できる。根拠と revision を表示する。直接の登録、本文と理由の編集、配信先の変更、retire と復元、Temporary Context との相互変換 |
| 作業（Work） | active、dormant、closed の Task と Project。Task の作成、編集、lease（活動期限）の延長、close、reopen と、Project の作成、編集、削除、フォルダの追加と削除。Project は作成のときにフォルダも登録できる。検索欄に ruling や decision の ID（先頭の 8 桁でよい）か語を入れると、選んだ Task の詳細の中で当たった項目と Current State の欄に色が付き、畳まれた項目は開いて、最初に当たった項目まで表示が移る |
| 設定（Settings） | 「状態」（容量、件数、知識があったのに起きた失敗）、「配信」（Bootstrap preview と配信量の上限）、「フォルダ」（Project の割当と、どの Project にも属さない「無視するフォルダ」の編集）、「一般」（エージェントの承認のオンオフ、ログイン時の起動、表示の言語）、「更新」（バージョンと更新、migration の適用） |

編集は、詳細の表示をその場で入力欄に変えて行う。⌘/Ctrl + Enter で保存し、Esc で取り消す。一覧は ↑↓ か j/k で移動し、/ で検索欄へ移る。retire した規則を書き戻す操作、似た Task がある中での Task の作成、削除、migration の適用は、理由や候補を見せて確認してから実行する。Bootstrap preview は入力したディレクトリで開くセッションに配信される内容を示し、TUI と同様に記録される。設定の「状態」にある「知識があったのに起きた失敗」は、メモリ、タスク、指示ファイルに知識があったのに起きた失敗を新しい順に並べ、知識があった場所と、同じ場所が名指された件数を示す。メモリとタスクはそこから開ける。ウィンドウを閉じてもトレイに残り、トレイのアイコンか、macOS では Dock のアイコンを押すと再び開く。終了するときはトレイのメニューの Quit を使う。設定の「起動」で「ログイン時に起動」にチェックを入れると、ログインのたびにアプリが起動する。表示の言語は日本語と英語を切り替えられる。CLI と TUI の文言は英語だけである。

TUI は四つの領域（Attention、Memories、Work、Settings & health）を持ち、デスクトップアプリとほぼ同じことができる。矢印か j/k で移動し、Enter で開き、Esc か ← で一段戻る。q はどの画面からでも Mashu を終了し、? はその画面のキーの説明を出す。`e` で編集欄が開くので、その場で直して Enter で保存する。`VISUAL` か `EDITOR` を設定していれば、そのエディタで開く。

ブラウザの一覧は 127.0.0.1 で開き、端末の幅に収まらない一覧を、本文を省略せずに一画面に並べる。Memory は status、配信先、Project、topic、本文の部分一致で、Task は状態と Project で絞り込める。採用や編集はできない。GET と HEAD 以外の要求は 405 で拒否し、ページを作る DB の transaction も READ ONLY にしている。

~~~bash
mashu gui
mashu gui --port 8700 --no-open
~~~

Ledger、Memory の revision、Task の ruling と checkpoint と artifact、過去の attempt と decision、event_log は履歴であるため、どの画面からも編集できない。

### 規則を直接登録する

本文は該当するすべてのセッションに配信されるので、規則だけを本文の上限（既定 120 字）以内で書く。理由、測定値、日付、経緯は `--why`（500 字まで）に渡す。`--why` は Ledger に根拠として残り、`mashu show` で読めるが、セッションには配信されない。

~~~bash
mashu remember "Run migrations before restarting the service"
mashu remember "Run migrations before restarting" --why "a restart against an old schema broke the API"
mashu remember "Deploy from the release branch" --project deployment
mashu remember "Keep the win rate between 40 and 60 percent" --topic difficulty
~~~

配信先は、何も指定しなければ always、`--project` を指定すれば project、`--topic` を指定すれば topic になる。`--project` を繰り返すと、その規則は指定したすべての Project に届く。配信先の違いは[配信の仕組み](#配信の仕組み)で説明する。

期限付きの条件は `--until` で Temporary Context として登録する。review は不要で、期限が来ると無効になる。期限は最長 14 日で、`--until` は `--project`、`--delivery`、`--topic`、`--force` と一緒には使えない。TUI の Memories で `c` を押すと、always か project の Memory と Temporary Context を相互に変換できる。topic の Memory は発動条件を、複数の Project に届く Memory はほかの Project を失うので、変換できない。

~~~bash
mashu remember "The staging host is down" --until 2d
~~~

### 事故を記録する

agent が `pain_report` で書く記録は、CLI の `mashu pain` からも記入できる。記録するのは、知識が無かったために誤った作業を実際に行った incident だけである。同じことを調べ直しただけの手間は記録しない。

| オプション | 使う場面 | 結果 |
|---|---|---|
| なし（`--prevention-kind rule`） | 記録しておくべき規則が無かった | `--prevention` が candidate の本文になる。本文の上限（既定 120 字）までで、経緯は `--what` に記入する |
| `--prevention-kind work --task TASK` | 一度修正すれば済む | candidate を作成せず、その Task の next actions に記入する |
| `--violated MEMORY` | 配信された Memory が遵守されなかった | candidate を作らず、配信の失敗の疑いとして記録する |
| `--ignored-task TASK` | Task の state や ruling に書いてあったのに活用しなかった。過去の decision が一つに絞れるときは `--ignored-decision` も添える | candidate を作らず、活用されなかった知識としてカウント |
| `--ignored-source FILE` | CLAUDE.md、AGENTS.md、skill に書いてあったのに活用しなかった。場所は `~` かリポジトリからのパス、または `skill <name>` で書く | 同上 |

~~~bash
mashu pain --what "Deployed twice" --prevention "Check the release ledger"
mashu pain --what "Deployed twice" --prevention "Check the release ledger" --violated 5e6f7a8b
mashu pain --what "Re-proposed a settled change" --prevention "Weigh the task rulings" --ignored-task 1a2b3c4d
mashu pain --what "Bad export" --prevention "Validate the manifest" --prevention-kind work --task 1a2b3c4d
~~~

`--prevention` が既にある active な Memory と類似している場合（pg_trgm の類似度が 0.45 以上）も、candidate を作成せず配信の失敗の疑いとして記録する。日本語の換言はこの類似度では検出できないので、遵守されなかった規則が分かっているときは `--violated` で明示する。

### candidate を review する

引数なしの `mashu review` は TUI を開く。

~~~bash
mashu review                      # TUI で candidate を一件ずつ判断する
mashu review --list               # 一覧だけ表示する（--all で保留中のものも出す）
mashu review --admit 1a2b3c4d --version 3 --delivery project --project deployment
mashu review --decline 1a2b3c4d --reason "Too specific to one run"
mashu review --changes            # Memory change proposal を TUI で判断する
mashu review --apply-change 1a2b3c4d --version 2
~~~

TUI では `y` で採用して配信先を選び、`e` で本文を直し、`r` で却下し、`s` で保留する。保留は candidate を pending のまま一時的に一覧から隠す操作で、隠したものは `d` で表示できる。容量を超えて採用できなかったときは、`e` で本文を短縮してから `y` をやり直す。

コマンドで採用するときは、一覧で読んだ version を `--version` に渡す。参照した後に candidate が変わっていれば拒否され、pending のまま残る。

### Task を閉じる

Task を close できるのは User だけである。agent は終わったと判断したら `task_propose_close` で理由付きの提案を置き、User がそれを受け入れるか、自分で outcome（completed、abandoned、superseded）を選んで閉じる。

~~~bash
mashu task close                  # open な Task と close の提案を一覧する画面を開く
mashu task close 1a2b3c4d --outcome completed --reason "Merged and released"
mashu task close 1a2b3c4d 5e6f7a8b --outcome superseded
mashu task reopen 1a2b3c4d
~~~

引数なしの `mashu task close` の画面では、提案のある Task が先頭に並ぶ。Enter で選択中の提案を受け入れ、`c`、`a`、`s` で outcome を自分で選び、`y` で一覧にあるすべての提案をまとめて受け入れる。提案のあとで Task の state が書き換わっていた提案（◌ の印）は、まとめての受け入れから外れ、一件ずつ確認してから受け入れる。

## 配信の仕組み

agent は自分が何を知らないかを知らないので、検索に任せた規則は必要なときに参照されない。そのため Mashu には Memory を検索する経路が無く、`session_bootstrap` がセッションの開始時に、そのセッションに当てはまる Memory をまとめて配信する。

| 配信先 | 届くセッション | 届く時点 | 向いている規則 |
|---|---|---|---|
| always | すべて | 開始時 | どの作業でも守る規則 |
| project | 選んだ Project のどれかのフォルダで開いたセッション | 開始時 | 特定のプロジェクトか、いくつかのプロジェクトだけで必要な規則 |
| topic | topic の Project が一致するセッション。Project が無ければすべて | 開始時には見出しの一行だけを配信。本文は agent がその作業を開始するときに読む | 特定作業の間だけ必要な規則 |

project は「どこで」を絞り、topic は「何の作業のあいだか」を絞る。topic は本文を push しないが、見出しと発動条件は毎回届くので、agent は何があっていつ読むべきかを把握した状態で本文を読むことができる。

`session_bootstrap` は次の順に返す。

1. always の Memory
2. 現在の Project の Memory
3. topic の見出し（名前、規則の数、発動条件）
4. active な Task の card（完全な Task ID、名前、goal、status、詳細の件数、最終確認日時）
5. 有効な Temporary Context
6. review を待つ candidate の件数

topic の本文と source、Task の approach、open questions、blockers、next actions の本文、Ledger、dormant と closed の Task は配信されない。agent は Task を続ける前に `task_get` で全文を読む。

### 容量

全量配信が成立する程度に Memory を小さく保つため、容量に上限を設定している。溢れた分を逃がす検索は無いので、上限を超える書き込みは一切受け付けずに全体を拒否する。拒否時には、現在の残量と、容量を空ける方法を示す。

~~~text
全体                 4000 token
Memory               2000 token（always は 800 まで。各 Project は always と合わせて 2000 まで）
Task cards            800 token / session（1 Task 200。入りきらない Task は名前だけを 200 まで）
Task detail           800 token / Task（常時は配信しない）
Decisions in force    800 token / Task（task_get が全文に足して返す。常時は配信しない）
Topic body            800 token / topic（常時は配信しない）
Temporary Context     400 token
~~~

topic の見出しの行も Memory の容量に数える。Project を持たない topic の行は always に、Project を持つ topic の行はその Project に入る。Task の card の予算は配信のときに効き、書き込みは拒否しない。最後の活動が新しい Task から順に card を載せ、入りきらない Task は短い ID、名前、最後の活動日だけを並べる。

上限と Memory 本文の字数（既定 120 字）は、デスクトップアプリの設定の「配信」にある「配信量の上限」か、TUI の Settings の Delivery limits で変更できる。値は DB の `setting` テーブルにある。書き込みの判定と `session_bootstrap` は呼ばれるたびにこの値を読むので、変更は保存した直後から有効となる。MCP server が agent に示す上限の数字だけは起動時に読むので、次に開くセッションから変更が反映される。上限を現在の使用量より下げても記録は消えないが、超えている間は量を増やす書き込みが拒否される。Task の card は古いものから配信されなくなる。タスクごとのユーザーの決定（ruling）の件数（既定 10）、決定 1 件の本文（既定 120 字）、決定 1 件の原文（既定 300 字）も同じ画面で変えられる。件数を下げても今ある決定は消えず、増やす書き込みだけが拒否される。

## Project とフォルダ

Project は一つのリポジトリで開いたセッションに届く規則と Task card の範囲で、Task の所属先でもある。フォルダ（route）は作業ディレクトリの path prefix を Project に対応づける。`mashu bootstrap` と `session_bootstrap` は、今のディレクトリからフォルダの対応をたどって Project を決める。チャットの gateway のように Project のフォルダで開かないセッションには、`mashu bootstrap --project <name>` と `session_bootstrap(project=...)` で Project を指定する。無関係なディレクトリは `--ignore` で、どの Project にも属さないと明示できる。

~~~bash
mashu project
mashu project --add deployment --about "Production releases"

mashu folder
mashu folder --add /work/service --project deployment
mashu folder --ignore /work/scratch
mashu folder --remove /work/service
~~~

project の Memory は、複数の Project に届けられる。いくつかのリポジトリで同じ規則を使うときは、Memory を一件だけ置き、配信先でそれぞれのリポジトリの Project を選ぶ。デスクトップアプリでは配信先の画面で Project をチェックし、TUI ではカンマ区切りで名前を入れる。容量は、届く Project のそれぞれで判定する。

~~~bash
mashu deliver 1a2b3c4d project --project enrai --project marimo
~~~

Project は `mashu project --remove <name>`、TUI の `x`、デスクトップアプリの削除で消せる。active な Memory、フォルダ、open な Task、未完了の topic、有効な Temporary Context、review を待つ candidate や変更の提案が残っている Project は、残っているものを示して拒否する。一度も使われていない Project は削除し、過去の記録が参照している Project は一覧から外して保管する。保管した Project の名前は再利用できない。

Task の card は、その Task の Project のセッションにだけ配信される。

## Topic

topic は、特定の作業をしているあいだだけ必要な規則のまとまりである。名前、発動条件の一文、Project を持ち、任意で action と原典（source）を持つ。セッションの開始時には `難易度較正 (9 rules): Before changing difficulty levers or win rates` のような見出しの一行だけが届き、agent はその作業に入るときに `memory_list(topic=...)` で本文を読む。

~~~bash
mashu topic
mashu topic --add 難易度較正 --project enrai --trigger "Before changing difficulty levers or win rates"
mashu topic --edit 難易度較正 --source "Projects/Enrai/難易度.md#レバー"
mashu topic --edit 委譲 --action delegate
mashu topic show 難易度較正
mashu topic --remove 難易度較正

mashu remember "Do not change ship stats to set difficulty" --topic 難易度較正
mashu deliver 1a2b3c4d topic --topic 難易度較正
~~~

プロジェクトのどの作業でも遵守する規則なら project を選択し、そのプロジェクトの一部の作業でのみ必要なら topic を選ぶ。特定の操作の直前に必ず目に入れたいなら、その topic に action を結びつけ、[PreToolUse hook](#pretooluse-hook-で特定操作の前に規則を示す) を利用する。一つの action に結びつく topic は一つだけで、action は topic の編集でだけ設定できる。

`--remove` で消せるのは active な規則を持たない topic だけである。一度も使われていない topic は削除され、retire した規則や提案が名前を参照している topic は、履歴を保つために archive されて一覧から消える。topic を作るのは User で、agent が作成できるのは、User の明示的な指示で規則を追加するか移すときのみである。

### topic の原典（source）

source は、topic の規則が要約している長い本文の場所である。Obsidian の vault のルートか、リポジトリのルートからの相対パスで書き、`#見出し` を添えてよい。絶対パス、`~` で始まるパス、`..` で外へ出るパスは拒否する。

vault の場所は環境変数 `MASHU_VAULT_ROOT` だけが持ち、DB には保存しない。`MASHU_VAULT_ROOT` が設定されていて、source の最初の要素が vault の直下にあれば、`memory_list(topic=...)` は source に加えて、絶対パス `source_path` と、そこにファイルがあるか `source_exists` を返す。bootstrap の見出しには source を載せない。

ノートの本文は `knowledge_read` が読む。source と同じ相対パスを受け取り、`.md` は省いてよく、`#見出し` があればその節だけを返す。`knowledge_search` は、パスか本文に語を含むノートの相対パスを返す。`knowledge_write` はノートを丸ごと作るか書き換える。読み書きする先（ナレッジの置き場）は設定で一つ選ぶ。

| 置き場 | 選ぶ設定 | 読み書きの仕方 |
|---|---|---|
| 手元の vault | `MASHU_VAULT_ROOT` | そのフォルダの中のファイルを読み書きする。書き換えた前の本文は `.mashu-history/` に残す |
| Google ドライブのフォルダ | `MASHU_DRIVE_FOLDER_ID` | User 自身のアカウント（`MASHU_DRIVE_REFRESH_TOKEN` などを設定したとき）か、サーバーに付いたサービスアカウントで、そのフォルダの下だけを読み書きする。書き換えた前の版はドライブの版の履歴に残し、期限で消えないよう保持の印を付ける。Cloud Run のように、メタデータサーバーから token を取れる所でだけ動く |

両方が設定されていれば、ドライブを読む。ドライブに同期した vault は、vault のルートに当たるフォルダの ID を渡せば、手元と同じ source で読める。サービスアカウントが見えるのは User が共有したフォルダだけなので、共有するフォルダが読める範囲を決める。

書き込みは承認を待たず、後から戻せる形で残す。`knowledge_read` はノート全体を返したときだけ版（`version`）を返し、書き換えにはその版を渡す。Obsidian の同期などで読んだ後に変わっていれば、書き換えは断られる。節だけの読み出しや、長さで切った読み出しには版が無いので、それを全体として書き戻すことはない。書き込みごとに、相対パス、新しい版、前の版、前の本文を残した場所を event_log に `knowledge_written` として記録する。本文そのものは DB に写さない。サービスアカウントは自分の保存容量を持たないため、サービスアカウントで入るときは、新しいノートを共有ドライブの中にしか作れず、マイドライブのフォルダでは既にあるノートの書き換えだけができる。User 自身のアカウントで入れば、マイドライブにも作れる。そのときの scope はドライブ全体（`drive`）である。`drive.file` はこのアプリが作ったファイルしか見えず、既にある vault を読めない。`drive.readonly` は書けない。どちらのアカウントでも、パスはフォルダから辿り、検索はフォルダの外の結果を捨てるので、tool が触れるのはそのフォルダの下だけである。削除の tool は無い。

## Project と Task

Project State は、セッションを開き直すたびに現在地を拾い直す手間を無くすためにある。どこまで進んだか、何を試して駄目だったか、なぜ今の方針なのかは、放っておくと git の履歴、リポジトリの文書、Obsidian、過去の会話に散らばり、agent が一か所から復元できなくなる。かといって作業の現況を Memory に入れると、古くならないことを前提にした Memory の容量を、やがて古くなる事実が占拠してしまう。

Task は Project に属する。Task は複数のセッションにまたがる作業だけに作り、一つの依頼や、大きな作業の一工程のためには作成しない。

~~~bash
mashu project --add website --folder ~/work/website

mashu task list                   # --dormant、--closed で状態を変える
mashu task show 1a2b3c4d
mashu task create "Add CLI help" --project mashu --goal "Every command explains itself"
mashu task touch 1a2b3c4d
~~~

新しいリポジトリを Mashu につなぐには、デスクトップアプリの作業画面で Project を作る。作成フォームでフォルダを選ぶと名前がフォルダ名で埋まり、作成すると、Project と、そのフォルダからその Project への対応が同じ transaction で登録される。フォルダは Project の画面で後から追加し、外せる。作成でも追加でも、そのフォルダがすでに別の Project か「無視するフォルダ」に属していれば、上書きせずに拒否するので、移すときは元の側から外してから加える。削除して保管された Project の Task は reopen できない。フォルダの欄は、どの画面でもシステムのフォルダ選択ダイアログで選べ、`~` から始まるパスを直接入力することもできる。

`mashu task create` と MCP の `task_create` は、`--project`（`project`）を省くと、今のディレクトリが属する Project に Task を置く。

Task の Current State は goal、approach、status、open questions、blockers、next actions からなる。Task が次のセッションへ渡すのは、この Current State と、User の裁定（ruling）と、artifact（外部成果物の場所）だけである。ruling は User がその作業について決めたことで、agent は User の言葉の原文を添えないと書けない。取り下げにも、その ruling についての User の言葉が要る。試したことや見つけたこと、測定、退けた案はプロジェクトの文書に書き、artifact で指す。agent が書いた過去の attempt と decision は消さずに残り、`mashu task show` や GUI で読めるが、agent には返らない。close のときの checkpoint は履歴として別に残る。

- open な Task は、活動が 14 日途切れると dormant になり、bootstrap から外れる。`mashu task touch` で活動期限を延長すると戻る
- User は CLI、TUI、デスクトップアプリで Task を作り、touch し、close し、reopen し、Current State を修正できる
- agent は MCP で Current State と履歴を記載する

## Agent の使い方

### MCP tool

MCP tool は 21 個存在する。引数と制限は各 tool の説明として記載されている。

| 分類 | Tool | 役割 |
|---|---|---|
| Memory | `session_bootstrap` | 開始時に一度呼び、Memory、Task の card、Temporary Context を受け取る |
| Memory | `pain_report` | 事故を Ledger に記録し、必要なら candidate を作成する |
| Memory | `memory_list` | Project の Memory を一覧する。`topic` を渡すと、その topic の本文と source を読む |
| Memory | `memory_get` | Memory の本文、revision、根拠、retire の理由を読む |
| Memory | `memory_admit` | User が残すよう求めた規則を、指示の原文つきの candidate にする。「エージェントの承認」がオンなら、その場で採用する |
| Memory | `memory_nominate` | agent 自身の置き換え案の後継を candidate として作成する |
| Memory | `memory_change_propose` | agent 自身の変更案（retire、replace、restore、redeliver）を proposal として置く |
| Memory | `memory_change_apply` | User が承認した proposal を適用する。「エージェントの承認」がオフなら置き換えの proposal は適用せず、User が review で適用する |
| Memory | `memory_change_instructed` | User が指示した retire、置き換え、復帰を、提案から適用まで一回で実行する。置き換えは「エージェントの承認」がオフなら提案にとどめ、User が review で適用する |
| Memory | `memory_redeliver` | User が指示した配信先の変更を、提案から適用まで一回で実行する |
| Memory | `memory_change_withdraw` | 不要となった proposal を取り下げる |
| Knowledge | `knowledge_read` | topic の source などのノートを、ナレッジの置き場から読む。`#見出し` でその節だけを返す |
| Knowledge | `knowledge_search` | パスか本文に語を含むノートを探し、相対パスを返す |
| Knowledge | `knowledge_write` | ノートを丸ごと作るか、読んだ版のまま変わっていなければ書き換える。前の本文は置き場に残す |
| Project State | `project_list` | Project、そのフォルダ、Task の件数を確認する |
| Project State | `task_create` | 類似した open な Task が無いか確かめてから Task を作成する |
| Project State | `task_get` | Current State の全文と、User の裁定を User の言葉つきですべて読む。Task を続ける前に必ず呼ぶ |
| Project State | `task_search` | Task の名前、Current State、User の裁定を検索する |
| Project State | `task_checkpoint` | Current State を書き換え、User の裁定の記録と取り下げ、artifact の追記をする。agent が Task を書く唯一の tool |
| Project State | `task_propose_close` | Task の終了を理由つきで提案する |
| Project State | `task_withdraw_close_proposal` | 終了の提案を取り下げる |

### agent が遵守すること

~~~text
誤った作業が実際に出た           → pain_report（あった知識は violated_memory_id / ignored_task_id / ignored_source で指す）
User が「覚えて」と言った          → memory_admit
User が Memory の retire、置き換え、復帰を指示した → memory_change_instructed
User が配信先の変更を指示した      → memory_redeliver
次のセッションへ作業を引き継ぐ     → task_checkpoint
作業が終わったと判断した           → task_propose_close
~~~

- `task_checkpoint` には、次のセッションが必要なものだけを渡す。User の裁定とその取り下げ、外部成果物の場所、goal と approach と blockers の変更、作業を止める前の状態が該当する。進捗、試行の結果、測定、採用しなかった案は commit とプロジェクトの文書に記載する
- 同じセッションが同じ Task を書くのは、作業を止める前の一回を目安とする。すぐにまた書きたくなった内容は進捗か測定なので、commit か文書に記載する。続けて書いた二回目も、拒否や警告はしない
- 作業が終わったと思ったら `task_propose_close` で提案する。status に書くと User が読んで close を打ち直すことになるが、提案なら一回のキー操作で受理される。終わったと見なすのは User がマージや受け入れをしたあとである。提案後に state を書くと提案が古くなるので、checkpoint を先に打ち、提案を最後にする
- agent 自身が考えた Memory の変更は proposal に留める。Temporary Context の登録、Memory の直接の操作、review は原則として User だけが行う

## コマンド一覧

各コマンドの詳しい使い方は `mashu <コマンド> --help` で読める。ID は一覧が表示する先頭 8 文字か、4 文字以上の一意な前方一致で指定できる。

| コマンド | 役割 |
|---|---|
| `mashu` | TUI を開く |
| `mashu status` | スキーマ、容量、review 待ちの件数、最近の Ledger、配信の失敗の疑い、使われなかった知識の件数、action つき topic の発火回数を表示する |
| `mashu bootstrap` | 今のディレクトリで開くセッションに届く内容と token 数を表示する |
| `mashu gui` | 読み取り専用の一覧をブラウザで開く |
| `mashu remember` | Memory か Temporary Context を直接登録する |
| `mashu pain` | 事故を記録する |
| `mashu review` | candidate と proposal を判断する |
| `mashu show REF` | Memory、candidate、Ledger、proposal の一件を、根拠と履歴つきで表示する |
| `mashu memories` | active な Memory を表示する。`--retired` で retire したものと理由を表示する |
| `mashu ledger` | Ledger を新しい順に表示する |
| `mashu revise REF` | Memory を改訂する。前の本文は revision として残る |
| `mashu deliver REF always\|project\|topic` | Memory の配信先を変更する |
| `mashu retire REF --reason REASON` | Memory を retire する。似た規則が出現すると、この理由を表示して確認を求める |
| `mashu restore REF --reason REASON` | retire した Memory を戻す |
| `mashu project`、`mashu folder`、`mashu topic` | Project、フォルダ、topic を一覧し、編集し、削除する |
| `mashu task` | Task を一覧し、編集する |
| `mashu guard ACTION` | ACTION に結びついた topic の規則を表示する。PreToolUse hook が呼ぶ |
| `mashu serve` | MCP server を起動する。`--http` で Streamable HTTP の server になる |
| `mashu desktop-backend` | デスクトップアプリが子プロセスとして起動する |
| `mashu admin migrate` | 未適用の migration を実行する |
| `mashu admin merge-from SOURCE` | 別のマシンの DB の記録を、id と履歴を保ったまま今の DB へ写す。同じ名前の Project と topic は一つにまとめる。`--apply` を付けるまでは件数を表示するだけ |
| `mashu admin drive-auth` | ドライブに User 自身のアカウントで入るための承認のページを開き、得た refresh token だけを標準出力に出す |

## 環境変数

| 変数 | 役割 |
|---|---|
| `MASHU_DATABASE_URL` | 接続先の PostgreSQL。無いか既定と同じ `dbname=mashu` なら `~/.config/mashu/database-url` の一行を読み、それも無ければ `dbname=mashu` |
| `MASHU_DATABASE_URL_FILE` | 上の接続文字列のファイルの場所を差し替える |
| `MASHU_AGENT` | MCP server が記録する agent の名前。`serve --agent` と同様 |
| `MASHU_PUBLIC_URL`、`MASHU_AUTH_SECRET`、`MASHU_LOGIN_PASSWORD`、`MASHU_HTTP_TOKEN` | `serve --http` の公開 URL、署名の鍵、OAuth のパスワード、固定の bearer token。[リモートから接続する](#リモートから接続する)を参照 |
| `MASHU_VAULT_ROOT` | Obsidian の vault の絶対パス。topic の source の解決と、`knowledge_read` と `knowledge_write` の読み書きする先に使用 |
| `MASHU_DRIVE_CLIENT_ID`、`MASHU_DRIVE_CLIENT_SECRET`、`MASHU_DRIVE_REFRESH_TOKEN` | ドライブに User 自身のアカウントで入るための OAuth クライアントと、`mashu admin drive-auth` で得た refresh token。三つとも設定するか、どれも設定しない。シークレットと refresh token は Secret Manager から渡す |
| `MASHU_DRIVE_FOLDER_ID` | `knowledge_read` と `knowledge_write` が読み書きする Google ドライブのフォルダの ID。設定すると `MASHU_VAULT_ROOT` より優先する |
| `MASHU_BANNED_PATTERNS` | 書き込みを拒否する禁止パターンのファイルの場所。検査の仕組みは [docs/memory.md](docs/memory.md) に記載 |
| `MASHU_GUARD_ACTIONS` | PreToolUse hook が action を判定する規則のファイルの場所。既定は `.mashu-guard-actions` |
| `MASHU_EXE` | デスクトップアプリが起動する `mashu` の実行ファイル |
| `MASHU_TEST_DB` | テスト用の DB の名前。既定は `mashu_test` |
| `MASHU_TOTAL_CAPACITY`、`MASHU_CAPACITY`、`MASHU_ALWAYS_CAPACITY`、`MASHU_PROJECT_CAPACITY`、`MASHU_CARD_OVERFLOW_CAPACITY`、`MASHU_TASK_CARD_CAPACITY`、`MASHU_TASK_DETAIL_CAPACITY`、`MASHU_TEMPORARY_CAPACITY`、`MASHU_TOPIC_CAPACITY`、`MASHU_CONTENT_LIMIT`、`MASHU_RULING_COUNT`、`MASHU_RULING_CHARS`、`MASHU_RULING_WORDS_CHARS` | 容量、本文の字数、Task ごとの ruling の件数と字数の既定値を差し替える。DB の `setting` テーブルに値がある上限には無効 |
| `MASHU_TASK_LEASE_DAYS` | Task の lease（活動期限）の日数。既定は 14 |
| `MASHU_MATCH_THRESHOLD` | 重複や類似を判定する trigram の類似度の閾値。既定は 0.45 |

## デスクトップアプリの仕組み

`desktop/` は Tauri 2 で作成したアプリである。アプリは `mashu desktop-backend` を子プロセスとして起動し、標準入出力に JSON を一行ずつ流して要求と応答をやりとりする。DB への接続は 1 本を開いたまま使い回すので、Neon のように遠い DB でも要求ごとの接続の手間がかからない。`mashu serve` も同じように接続を使い回す。書き込みは TUI と同じ関数（`review_actions`、`memory_actions`、`task_actions`、`application`）を通るので、version の照合、容量の上限は TUI と同様に機能する。

起動する `mashu` は次の順に探す。

1. 環境変数 `MASHU_EXE`
2. `cargo run` で起動した開発ビルドは、ビルドした checkout の `.venv` にある `mashu`
3. 設定の「バージョン」で指定した checkout の `.venv` にある `mashu`
4. 手元でリリースビルドしたときは、そのアプリがある checkout の `mashu`
5. PATH と `~/.local/bin` にある `mashu`。checkout の `.venv` への symlink なら、その checkout を更新の対象にする

どれも見つからなければ、[デスクトップアプリから導入](#デスクトップアプリから導入)で説明した最初の画面を出す。checkout はあるのに DB が無いときは「データベースを作成」を、PostgreSQL に接続できないときは「再試行」を出す。

30 分ごとと、更新ボタンを押したときに DB を読み、review を待つ candidate、proposal、close の提案が増えると OS の通知を出す。Neon のような DB は 5 分問い合わせがないと計算資源を止めるので、それより短い間隔で読み続けて止まらなくなることを避けている。トレイのアイコンのツールチップに、それぞれの件数を出す。画面の文言は `desktop/ui/i18n.js` の辞書にまとめてあり、キーは DB と CLI で使う名前（`admit`、`dormant` など）である。

ログイン時の起動は、macOS では `~/Library/LaunchAgents/dev.mashu.desktop.plist` の LaunchAgent（ログイン時に macOS がプログラムを起動するための設定ファイル）、Windows ではレジストリの `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` に登録する。登録は有効にした時点の実行ファイルのパスを指すので、有効なままアプリを別の場所へ移すと、ログイン時には古い場所のアプリが起動しようとする。そこでアプリは起動のたびに、有効なら今の実行ファイルで登録し直す。ただし checkout の中でビルドしたアプリから起動したときは、試しに動かしただけで登録を奪わないよう、登録し直さない。

### 更新

アプリは起動時と一日ごとに origin のリリースのタグを確認し、アプリか checkout より新しい正式版があれば、ナビゲーションの下に通知を出す。設定の「バージョン」の「更新」を押すと、backend を止めたまま以下の作業を順に実行する。

1. checkout の main をそのタグまで fast-forward する
2. `uv sync --extra mcp` と `mashu admin migrate` を実行する
3. アプリを GitHub Release の配布物で入れ替えて、再起動する

checkout に commit していない変更があるとき、main 以外のブランチにいるとき、main にタグに無いコミットがあるときは、何も変えずに理由を示す。途中で失敗しても、もう一度「更新」を押せば続きから進む。手元でビルドしたアプリは checkout だけを更新するので、アプリは `cargo run` で起動し直す。Windows のアプリは backend を `.venv\Scripts\python.exe -m mashu` で起動する。MCP server を `mashu.exe` で登録した agent のセッションが開いていると `uv sync` が失敗するので、そのセッションを閉じてから更新するか、[MCP server を登録する](#mcp-server-を登録する)の手順で `python.exe` から登録し直す。

アプリからの更新は、各段階、`mashu admin migrate` の出力、失敗の理由を `update.log` に追記する。場所は、Mac では `~/Library/Application Support/dev.mashu.desktop/update.log`、Windows では `%APPDATA%\dev.mashu.desktop\update.log` である。Windows のインストーラはアプリの終了後に動作し、その成否は画面に表示されないので、アプリを入れ替えた次の起動時に、起動したバージョンを記録する。`update.log` に書き込めないときは、更新を開始しない。スクリプトによる更新は、進捗を端末に表示し、`update.log` には記録しない。

同じ更新はスクリプトでも実行できる。checkout で以下を実行すると、上記の 3 段階を同じ順に実行し、最後にアプリを再起動する。アプリは、Mac では `/Applications/Mashu.app` を置き換え、Windows ではインストーラで再インストールする。スクリプトは、ダウンロードした配布物を Release の `SHA256SUMS` と照合してから使用する。

| 入れるもの | macOS | Windows |
|---|---|---|
| 最新の正式版 | `tools/update.sh` | `tools\update.ps1` |
| プレリリースを含む最新のリリース | `tools/update.sh --pre` | `tools\update.ps1 -Pre` |

アプリの設定で別の checkout を指定している場合、スクリプトは何も変更せずに、指定されている checkout を表示する。アプリからの更新は、導入済みのアプリのバージョンにかかわらず、`4.2.0-beta.1` のようなプレリリースを更新先に選択しない。プレリリースを導入できるのは `--pre`（Windows では `-Pre`）のみである。プレリリースを導入したアプリも、それより新しい正式版が公開されれば、アプリから更新できる。

### 手元でビルドする

Rust と、Windows では WebView2 が必要。

~~~bash
cd desktop/src-tauri
cargo run
~~~

Mac の配布物には、.app 全体に ad-hoc 署名を掛けている。掛けていないと、ダウンロードしたものが「壊れている」と表示されて開けない。

## 開発

~~~bash
uv run pytest -q
uv run ruff check
uv run ruff format
~~~

### テスト

テストは実際の PostgreSQL に対して実行し、テスト用の DB を実行ごとに作成する。DB の名前の既定は `mashu_test` で、`MASHU_TEST_DB` で変更可能。テストは一つの DB を共有し、各テストの前に DELETE で空にする。TRUNCATE はテーブルのファイルを作り直し、そのたびに PostgreSQL の checkpoint で fsync が増えるので使わない。追記のみの表の trigger を `session_replication_role = replica` で外すので、テストを実行する role には superuser の権限が必要である。

main への push と pull request では、GitHub Actions の CI（`.github/workflows/ci.yml`）が ruff の検査とテストを実行する。テストは Ubuntu の Python 3.11 と 3.13、Windows の Python 3.13 で、それぞれ PostgreSQL 17 に対して実行される。

テストを追加するときは、次を優先する。

- 新しいテストを書く前に、既存のテストを拡張する
- 状態は conftest の共有 fixture で作成する
- 不変条件は、MCP、service、DB のうち一か所でのみ確認する
- 画面や CLI の文言ではなく、DB の状態を確認する

実際の呼び出し元（MCP の tool、CLI、TUI、git hook）が作成しない入力や状態のテストは追加しない。TUI の見た目（列幅、カーソル位置、端末の高さ、ANSI の有無）やキーの移動だけを確認するテストも追加しない。DB を作るのは、conftest が実行の始めに用意する DB と、2 つの store を要する `admin merge-from` のテストの DB だけにする。1 回の作成で PostgreSQL の fsync が数百回発生するので、古いスキーマの DB の再現のように、テストのために DB を作るテストは追加しない。

### リリース

バージョン番号は `src/mashu/__init__.py` の `__version__` だけに書き、pyproject.toml はそこから読む。バージョンは SemVer で書く。`3.0.1` のように数字だけなら正式なリリースで、`3.1.0-beta.2` のように `-alpha.N`、`-beta.N`、`-rc.N` が付けばプレリリースである。SemVer のうちこの 3 つの書き方のみを使うのは、Python も同じ文字列をバージョンとして解釈できる（`3.1.0-beta.2` は `3.1.0b2` と解釈する）からである。

リリースは、main の checkout で `tools/release.sh <version>` を実行して作成する。スクリプトはバージョンを書き換えて main へ commit と push をし、main の CI が通るのを待ってから `v<version>` のタグを push する。タグの CI は、タグのバージョンが `__version__` と一致すること、そのコミットが main にあって CI を通っていることを確認してから、GitHub Release を下書きで作成する。続いて Mac と Windows のアプリをビルドし、更新用の配布物、その署名、両方を載せた `latest.json` を下書きに加える。最後に、`tools/update.sh` と `tools/update.ps1` が照合に使う `SHA256SUMS` を加えてから公開する。

バージョンに `-` を含むタグは、プレリリースとして公開し、Latest にしない。アプリの updater は Latest のリリースの `latest.json` を読むので、プレリリースを公開しても、利用者が更新で受け取るものは変わらない（[更新](#更新)を参照）。正式なリリースを公開すると、`-` より前のバージョンがそれと同じか古いプレリリースは、`--pre` でも選ばれなくなる。そのため CI は、v で始まるそれらのプレリリースをタグごと削除する。たとえば `v4.2.0` を公開すると `v4.2.0-beta.1` は削除され、`v4.2.1-beta.1` は残る。

アプリの updater は、`tauri.conf.json` の公開鍵で配布物の署名を確認する。秘密鍵はリポジトリの secret `TAURI_SIGNING_PRIVATE_KEY` に置き、パスフレーズを付けたときは `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` にも置く。無いとアプリのビルドが失敗する。

### 仕様を変えるとき

コードと、対応する仕様書（`docs/`）を同じコミットで修正する。仕様書には現在の仕様とその理由だけを書き、撤回した設計と経緯を残さない。

## 主な配置

~~~text
docs/memory.md               Memory の仕様書
docs/project-state.md        Project State の仕様書
migrations/                  連番の SQL。mashu admin migrate が順に実行する
src/mashu/                   実装（remote.py が serve --http の認証）
Dockerfile                   serve --http を動かすコンテナ
desktop/                     Tauri のデスクトップアプリ（src-tauri/ が Rust、ui/ が画面）
tests/                       実際の PostgreSQL に対するテスト
tools/sessionstart_guard.py  SessionStart hook
tools/pretooluse_guard.py    action 付き topic を示す PreToolUse hook
tools/release.sh             バージョンを更新してタグと GitHub Release を作成
tools/update.sh, update.ps1  checkout とアプリをリリースへ更新。--pre でプレリリースを導入
hooks/                       pre-commit と commit-msg
.github/workflows/ci.yml     GitHub Actions の CI
~~~

## 補遺

*摩周湖は世界最高クラスの透明度が観測されたことで知られており、どこまでも遡って追跡できる knowledge state を目指して命名した。摩周湖には流れ込む川も流れ出る川も無く、外の流れに属さない閉じた湖という地形は、特定の agent に依存しない独立した knowledge layer という設計思想に対応する。摩周湖は霧で見えないことでも有名であり、本プロジェクトの意義は、霧を晴らして何を信頼してよいかを人が判断できる状態にすることにある。*
