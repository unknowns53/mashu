# Mashu（摩周）

[English](README.md) | 日本語

Mashu は、Claude Code や Codex など複数の AI agent が共有する外部記憶である。記録するのは、忘れたことで実際に損害が出たルールのみに限定し、「あとで役に立ちそう」「念のため残しておきたい」という理由では保存しない。記録すべき情報を推測して溜め込む一般的なメモリとは異なり、いわば実害を伴った「失敗記録集」である。

基本理念は CLAUDE.md や AGENTS.md と同じく、新規セッションに何が重要であるかを伝達することである。Mashu は、実害から生起する指示を複数の CLI が共有できる形で管理するもので、指示ファイルには無い以下の仕組みを持つ。

- 承認プロセス<br>
事故の記録または User の明示指示を根拠とする。agent が独自に提案した規則は、User が承認するまで有効にならない。
- 配信先の選択<br>
全セッション・特定ディレクトリ・特定の作業中といった三段階で、必要なセッションにのみ配信する。
- 出所と履歴<br>
規則の改訂、誰がどの指示で承認したか、遵守しなかった記録を append-only で残し、後から書き換えさせない。
- 作業状態の引き継ぎ<br>
セッションをまたぐ作業の現在地、User がその作業について決定したこと、成果物の場所を Task として次のセッションに渡す。

長い本文は持たない。ドメイン知識、要件定義、設計案などは、たとえば Obsidian の vault やリポジトリを原典とし、Mashu はその場所を指す。ノートの本文は DB に写さず、agent が求めたときに原典から読んで返す（[topic の原典](docs/usage.ja.md#topic-の原典source)を参照）。

## ドキュメント

| 内容 | 参照先 |
|---|---|
| インストールと動作確認 | [デスクトップアプリ](#デスクトップアプリから導入) / [コマンドライン](#コマンドラインから導入) / [導入の確認](#導入の確認) |
| Agent から使う | [MCP server と hook の設定](docs/setup.ja.md) / [リモートから接続する](docs/setup.ja.md#リモートから接続する) |
| 日常の操作 | [使い方](docs/usage.ja.md) / [Uramashu](docs/usage.ja.md#uramashu裏摩周) / [更新](docs/usage.ja.md#更新) |
| コマンドと設定値 | [MCP tool](docs/reference.ja.md#mcp-tool) / [CLI](docs/reference.ja.md#コマンド一覧) / [環境変数](docs/reference.ja.md#環境変数) |
| 開発 | [手元でビルドする](docs/development.ja.md#手元でビルドする) / [テスト](docs/development.ja.md#テスト) / [リリース](docs/development.ja.md#リリース) |
| 仕様 | [Memory](docs/memory.ja.md) / [Project State](docs/project-state.ja.md) |

<details>
<summary>Mashu が持つ記録と配信期間（Memory、Task、Temporary Context、Ledger）</summary>

| 種類 | 中身 | 新規セッションへの配信 | 寿命 |
|---|---|---|---|
| Memory | 遵守する規則。既定で上限 120 字 | セッション開始時か、特定作業の開始時に配信される | User が廃止（retire）するまで |
| Task | 複数のセッションにまたがる作業の現在地、User の裁定（ruling）、成果物の場所 | 名前、goal、status、段階（指定時）等を記載した card を配信。全文は `task_get` で取得 | User が終了（close）するまで。14 日活動が無いと休止（dormant）になり、配信されなくなる |
| Temporary Context | 期限付きの条件 | User が登録したものだけが開始時に配信される | 最長 14 日 |
| Ledger | 事故の報告、User の指示等の記録 | 配信されない | 追記のみで、永久 |

Task は Project にまとめる。仕様書では、この二つを合わせて Project State と呼ぶ。規則が Memory に昇格する経路は[規則が Memory になるまで](docs/usage.ja.md#規則が-memory-になるまで)、配信先と容量は[配信の仕組み](docs/usage.ja.md#配信の仕組み)に記載する。

</details>

## 導入

### 必要なもの

- PostgreSQL と、その標準の拡張 pg_trgm。PostgreSQL 17 で動作確認済。類似判定には pg_trgm を利用。
- Python 3.11 以上
- [uv](https://docs.astral.sh/uv/)
- git

### デスクトップアプリから導入

[GitHub Releases](https://github.com/unknowns53/mashu/releases) には、正式版ごとに Mac（Apple silicon）用の `Mashu_aarch64.app.tar.gz` と、Windows 用のインストーラ `Mashu_<版>_x64-setup.exe` を用意している。Mac の配布物は、展開すると `Mashu.app` になる。

Apple および Microsoft の開発者証明書による署名は行っていない。Mac では、初回に「開発元を確認できない」と表示されるので、システム設定の「プライバシーとセキュリティ」で「このまま開く」をクリックする。Windows では、SmartScreen の警告から実行を許可する。

初回起動時、本アプリは Mashu の本体を検索し、見つからなければ既存の場所を指定するかアプリに導入させるかを選ぶ画面を表示する。agent への接続（MCP server と hook の登録）は各ツールの設定ファイルを書き換えるため、アプリでは実行しない。[接続と設定](docs/setup.ja.md)の手順で設定する。

<details>
<summary>初回起動時の自動導入と再開の条件</summary>

アプリに導入させる場合、アプリは git、uv、PostgreSQL が揃っていて PostgreSQL が動作しているか確認し、不足しているものと導入方法を示す。揃っていれば、空のフォルダに最新の正式版を clone し、`uv sync --extra mcp`、DB `mashu` の作成、`mashu admin migrate`（DB のスキーマを最新にする SQL の適用）を順に実行する。

途中で失敗しても、同じフォルダを指定して押し直せば続きから進む。続けられるのは、そのフォルダが同じリポジトリの clone で、手元の変更や `origin/main` に無いコミットが無いときに限る。`MASHU_DATABASE_URL` または `~/.config/mashu/database-url` が既定以外の DB を指すときは、DB を作成せずに `mashu admin migrate` のみを実行する。

</details>

### コマンドラインから導入

PostgreSQL が動作している状態で、clone したディレクトリで以下を実行する。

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

### 導入の確認

`mashu status` の先頭に未適用の migration が表示された場合は、`mashu admin migrate` を実行する。`mashu bootstrap` は、現在のディレクトリで開くセッションに配信される内容と、その token 数を表示する。

~~~bash
mashu status
mashu bootstrap
mashu --version
~~~

## Agent から使う

Mashu は stdio の MCP server として動作する。Claude Code の基本的な登録は以下のとおりである。

~~~bash
claude mcp add mashu \
  --scope user \
  --env MASHU_DATABASE_URL=dbname=mashu \
  -- /path/to/mashu/.venv/bin/mashu serve --agent claude
~~~

Windows、Codex、Hermes Agent での登録方法と SessionStart・PreToolUse hook の設定は[接続と設定](docs/setup.ja.md)を参照。

## 操作と更新

デスクトップアプリのほか、TUI（`mashu`）と閲覧専用のブラウザ画面（`mashu gui`）が利用できる。[更新](docs/usage.ja.md#更新)はアプリの設定画面または `tools/update.sh`（Windows では `tools\update.ps1`）から行う。

## 補遺

*摩周湖は世界最高クラスの透明度が観測されたことで知られており、どこまでも遡って追跡できる knowledge state を目指して命名した。摩周湖には流れ込む川も流れ出る川も無く、外の流れに属さない閉じた湖という地形は、特定の agent に依存しない独立した knowledge layer という設計思想に対応する。摩周湖は霧で見えないことでも有名であり、本プロジェクトの意義は、霧を晴らして何を信頼してよいかを人が判断できる状態にすることにある。*
