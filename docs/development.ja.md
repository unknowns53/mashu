# 開発と内部構成

[English](development.md) | 日本語

[README](../README.ja.md) | [接続と設定](setup.ja.md) | [使い方](usage.ja.md) | [リファレンス](reference.ja.md)

## 目次

- [デスクトップアプリの仕組み](#デスクトップアプリの仕組み)
- [手元でビルドする](#手元でビルドする)
- [テスト](#テスト)
- [リリース](#リリース)
- [仕様を変更するとき](#仕様を変更するとき)
- [主な配置](#主な配置)

## デスクトップアプリの仕組み

`desktop/` は Tauri 2 で作成したアプリである。アプリは `mashu desktop-backend` を子プロセスとして起動し、標準入出力に JSON を一行ずつ流して要求と応答をやりとりする。DB への接続は 1 本を開いたまま使い回すため、Neon のように遠い DB でも要求ごとの接続の手間がかからない。`mashu serve` も同様に接続を使い回す。書き込みは TUI と同じ関数（`review_actions`、`memory_actions`、`task_actions`、`application`）を通るため、version の照合や容量の上限は TUI と同様に機能する。

アプリおよびスクリプトによる更新手順は [更新](usage.ja.md#更新) に記載する。

<details>
<summary>起動する mashu の検索順と初回・異常時の画面</summary>

起動する `mashu` は以下の順に検索する。

1. 環境変数 `MASHU_EXE`
2. `cargo run` で起動した開発ビルドは、ビルドした checkout の `.venv` にある `mashu`
3. 設定の「バージョン」で指定した checkout の `.venv` にある `mashu`
4. 手元でリリースビルドしたときは、そのアプリがある checkout の `mashu`
5. PATH と `~/.local/bin` にある `mashu`。checkout の `.venv` への symlink なら、その checkout を更新の対象にする

いずれも該当しなければ、[デスクトップアプリから導入](../README.ja.md#デスクトップアプリから導入)で記載した最初の画面を表示する。checkout はあるのに DB が無いときは「データベースを作成」を、PostgreSQL に接続できないときは「再試行」を表示する。アプリに checkout が登録されていないときは backend が報告する checkout を使用し、それも分からなければ同じ画面で checkout を指定できる。接続先が既定以外の DB なら、作成せずに案内のみを表示する。

</details>

<details>
<summary>通知ポーリングとログイン時起動の内部仕様</summary>

**通知ポーリングと文言辞書**

毎時 0 分と、更新ボタンを押したときに DB を読み、review を待つ candidate、proposal、close の提案が増えると OS の通知を出す。Neon のような DB は 5 分問い合わせがないと計算資源を止めるため、それより短い間隔で読み続けて止まらなくなることを避けている。時刻を区切りに揃えるのは、同じ DB を利用する複数のマシンが別々の時刻に起こさないためである。トレイのアイコンのツールチップに、それぞれの件数を表示する。画面の文言は `desktop/ui/i18n.js` の辞書にまとめてあり、キーは DB と CLI で使用する名前（`admit`、`dormant` など）である。

**ログイン時の起動**

ログイン時の起動は、macOS では `~/Library/LaunchAgents/dev.mashu.desktop.plist` の LaunchAgent（ログイン時に macOS がプログラムを起動するための設定ファイル）、Windows ではレジストリの `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` に登録する。登録は有効にした時点の実行ファイルのパスを指すため、有効なままアプリを別の場所へ移すと、ログイン時には古い場所のアプリが起動しようとする。そこでアプリは起動のたびに、有効なら現在の実行ファイルで登録し直す。ただし checkout の中でビルドしたアプリから起動したときは、試しに動かしただけで登録を奪わないよう、登録し直さない。

</details>

## 手元でビルドする

Rust と、Windows では WebView2 が必要である。

~~~bash
cd desktop/src-tauri
cargo run
~~~

Mac の配布物には、`.app` 全体に ad-hoc 署名を掛けている。掛けていないと、ダウンロードしたものが「壊れている」と表示されて開けない。

## テスト

~~~bash
uv run pytest -q
uv run ruff check
uv run ruff format
~~~

テストは実際の PostgreSQL に対して実行し、テスト用の DB を実行ごとに作成する。DB の名前の既定は `mashu_test` で、`MASHU_TEST_DB` で変更可能である。テストは一つの DB を共有し、各テストの前に DELETE で空にする。TRUNCATE はテーブルのファイルを作り直し、そのたびに PostgreSQL の checkpoint で fsync が増えるため使用しない。追記のみの表の trigger を `session_replication_role = replica` で外すため、テストを実行する role には superuser の権限が必要である。

main への push と pull request では、GitHub Actions の CI（`.github/workflows/ci.yml`）が ruff の検査とテストを実行する。テストは Ubuntu の Python 3.11 と 3.13、Windows の Python 3.13 で、それぞれ PostgreSQL 17 に対して実行される。

テストを追加するときは、以下を優先する。

- 新しいテストを書く前に、既存のテストを拡張する
- 状態は conftest の共有 fixture で作成する
- 不変条件は、MCP、service、DB のうち一か所でのみ確認する
- 画面や CLI の文言ではなく、DB の状態を確認する

実際の呼び出し元（MCP の tool、CLI、TUI、git hook）が作成しない入力や状態のテストは追加しない。TUI の見た目（列幅、カーソル位置、端末の高さ、ANSI の有無）やキーの移動のみを確認するテストも追加しない。DB を作成するのは、conftest が実行の始めに用意する DB と、2 つの store を要する `admin merge-from` のテストの DB のみにする。1 回の作成で PostgreSQL の fsync が数百回発生するため、古いスキーマの DB の再現のように、テストのために DB を作成するテストは追加しない。

## リリース

バージョン番号は `src/mashu/__init__.py` の `__version__` のみに記載し、`pyproject.toml` はそこから読む。バージョンは SemVer で記載する。`3.0.1` のように数字のみなら正式なリリースで、`3.1.0-beta.2` のように `-alpha.N`、`-beta.N`、`-rc.N` が付けばプレリリースである。SemVer のうちこの 3 つの書き方のみを使用するのは、Python も同じ文字列をバージョンとして解釈できる（`3.1.0-beta.2` は `3.1.0b2` と解釈する）ためである。

リリースは、main の checkout で `tools/release.sh <version>` を実行して作成する。スクリプトはバージョンを書き換えて main へ commit と push をし、main の CI が通るのを待ってから `v<version>` のタグを push する。タグの CI は、タグのバージョンが `__version__` と一致すること、そのコミットが main にあって CI を通っていることを確認してから、GitHub Release を下書きで作成する。続いて Mac と Windows のアプリをビルドし、更新用の配布物、その署名、両方を載せた `latest.json` を下書きに加える。最後に、`tools/update.sh` と `tools/update.ps1` が照合に使用する `SHA256SUMS` を加えてから公開する。

<details>
<summary>プレリリースの扱いと fork での署名設定</summary>

バージョンに `-` を含むタグは、プレリリースとして公開し、Latest にしない。アプリの updater は Latest のリリースの `latest.json` を読むため、プレリリースを公開しても、利用者が更新で受け取るものは変わらない（[更新](usage.ja.md#更新)を参照）。正式なリリースを公開すると、`-` より前のバージョンがそれと同じか古いプレリリースは、`--pre` でも選ばれなくなる。そのため CI は、v で始まるそれらのプレリリースをタグごと削除する。たとえば `v4.2.0` を公開すると `v4.2.0-beta.1` は削除され、`v4.2.1-beta.1` は残る。

タグの CI は、`tauri.conf.json` の updater の endpoint を、ビルドしたリポジトリの `latest.json` に書き換える。fork でリリースするときは、自分の鍵の公開鍵を `tauri.conf.json` の `pubkey` に置き、下の secret も自分の秘密鍵にする。アプリの updater は、`tauri.conf.json` の公開鍵で配布物の署名を確認する。秘密鍵はリポジトリの secret `TAURI_SIGNING_PRIVATE_KEY` に置き、パスフレーズを付けたときは `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` にも置く。無いとアプリのビルドが失敗する。

</details>

## 仕様を変更するとき

コードと、対応する仕様書（`docs/`）を同じコミットで修正する。仕様書には現在の仕様とその理由のみを記載し、撤回した設計と経緯を残さない。

## 主な配置

~~~text
docs/setup.ja.md             Agent ごとの接続、hook、リモート接続
docs/usage.ja.md             日常操作、更新、配信、Project、Topic、Task
docs/reference.ja.md         MCP tool、agent の運用規律、CLI コマンド、環境変数
docs/development.ja.md       デスクトップアプリの内部動作、ビルド、テスト、リリース
docs/memory.ja.md            Memory の仕様書
docs/project-state.ja.md     Project State の仕様書
migrations/                  連番の SQL。mashu admin migrate が順に実行する
src/mashu/                   実装（remote.py が serve --http の認証）
Dockerfile                   serve --http を動かすコンテナ
desktop/                     Tauri のデスクトップアプリ（src-tauri/ が Rust、ui/ が画面）
uramashu/                    Uramashu（別配布の uramashu.pyz）
tests/                       実際の PostgreSQL に対するテスト
tools/sessionstart_guard.py  SessionStart hook
tools/pretooluse_guard.py    action 付き topic を示す PreToolUse hook
tools/release.sh             バージョンを更新してタグと GitHub Release を作成
tools/update.sh, update.ps1  checkout とアプリをリリースへ更新。--pre でプレリリースを導入
hooks/                       pre-commit と commit-msg
.github/workflows/ci.yml     GitHub Actions の CI
~~~
