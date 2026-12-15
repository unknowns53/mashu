# リファレンス

[English](reference.md) | 日本語

[README](../README.ja.md) | [接続と設定](setup.ja.md) | [使い方](usage.ja.md) | [開発](development.ja.md)

## 目次

- [MCP tool](#mcp-tool)
- [agent が遵守すること](#agent-が遵守すること)
- [コマンド一覧](#コマンド一覧)
- [環境変数](#環境変数)

## MCP tool

MCP tool は 20 個存在する。引数と制限は各 tool の説明として記載されている。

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
| Knowledge | `knowledge_read` | topic の source などのノートを、ナレッジの置き場から読む。`#見出し` でその節のみを返す |
| Knowledge | `knowledge_search` | パスまたは本文に語を含むノートを検索し、相対パスを返す |
| Project State | `project_list` | Project、そのフォルダ、Task の件数を確認する |
| Project State | `task_create` | 類似した open な Task が無いか確認してから Task を作成する |
| Project State | `task_get` | Current State の全文と、User の裁定を User の言葉つきですべて読む。Task を続ける前に必ず呼ぶ |
| Project State | `task_search` | Task の名前、Current State、User の裁定を検索する |
| Project State | `task_checkpoint` | Current State を書き換え、User の裁定の記録と取り下げ、artifact の追記をする。agent が Task を書く唯一の tool |
| Project State | `task_propose_close` | Task の終了を理由つきで提案する |
| Project State | `task_withdraw_close_proposal` | 終了の提案を取り下げる |

## agent が遵守すること

~~~text
誤った作業が実際に出た                              → pain_report（あった知識は violated_memory_id / ignored_task_id / ignored_source で指す）
User が「覚えて」と言った                           → memory_admit
User が Memory の retire、置き換え、復帰を指示した  → memory_change_instructed
User が配信先の変更を指示した                       → memory_redeliver
次のセッションへ作業を引き継ぐ                      → task_checkpoint
作業が終わったと判断した                            → task_propose_close
~~~

- `task_checkpoint` には、次のセッションが必要なもののみを渡す。User の裁定とその取り下げ、外部成果物の場所、goal と approach と blockers の変更、作業を止める前の状態が該当する。進捗、試行の結果、測定、採用しなかった案は commit とプロジェクトの文書に記載する
- `task_checkpoint` は原則として 1 セッション、1 Task につき作業を離れる前に 1 回実行する。作業の段階が分かれば `phase` に指定する。段階を変更するためだけに記録する必要は無い。記録後に User が新たな決定をした場合等、2 回目以降の書き込みも可能である
- User によるマージや受け入れが済んだら、`task_propose_close` で終了を提案する。提案後に state を変更すると受理時に再確認が必要になるため、`task_checkpoint` を先に実行する
- agent 自身が考えた Memory の変更は proposal に留める。Temporary Context の登録、Memory の直接の操作、review は原則として User のみが行う

## コマンド一覧

各コマンドの詳しい使い方は `mashu <コマンド> --help` で読める。ID は一覧が表示する先頭 8 文字、または 4 文字以上の一意な前方一致で指定できる。

User の決定に当たるコマンド（`remember`、`retire`、`restore`、`revise`、`deliver`、`review` の `--admit`・`--decline`・`--apply-change`・`--decline-change`、`task close`、`task reopen`）は、標準入力と標準出力が端末でなければ拒否する。`review --withdraw-change` は端末が無くても使用できるが、その場合は User の指示で queue された replace を取り下げられない。agent が自分のシェルから User の決定を代わりに実行しないための制限で、意図して端末を用意すれば越えられる。

| コマンド | 役割 |
|---|---|
| `mashu` | TUI を開く |
| `mashu status` | スキーマ、容量、review 待ちの件数、最近の Ledger、配信の失敗の疑い、活用されなかった知識の件数、action つき topic の提示回数を表示する |
| `mashu bootstrap` | 現在のディレクトリで開くセッションに配信される内容と token 数を表示する |
| `mashu gui` | 読み取り専用の一覧をブラウザで開く |
| `mashu remember` | Memory または Temporary Context を直接登録する |
| `mashu pain` | 事故を記録する |
| `mashu review` | candidate と proposal を判断する |
| `mashu show REF` | Memory、candidate、Ledger、proposal の一件を、根拠と履歴つきで表示する |
| `mashu memories` | active な Memory を表示する。`--retired` で retire したものと理由を表示する |
| `mashu ledger` | Ledger を新しい順に表示する |
| `mashu revise REF` | Memory を改訂する。前の本文は revision として残る |
| `mashu deliver REF always\|project\|topic` | Memory の配信先を変更する |
| `mashu retire REF --reason REASON` | Memory を retire する。類似した規則が再度挙がると、この理由を表示して確認を求める |
| `mashu restore REF --reason REASON` | retire した Memory を戻す |
| `mashu project`、`mashu folder`、`mashu topic` | Project、フォルダ、topic を一覧し、編集し、削除する |
| `mashu task` | Task を一覧し、編集する |
| `mashu guard ACTION` | ACTION に結びついた topic の規則を表示する。PreToolUse hook が呼ぶ |
| `mashu serve` | MCP server を起動する。`--http` で Streamable HTTP の server になる |
| `mashu desktop-backend` | デスクトップアプリが子プロセスとして起動する。アプリは `MASHU_DESKTOP_APP=1` を付けて起動し、これが無い backend はエージェントの承認をオンにする要求を拒否する |
| `mashu admin migrate` | 未適用の migration を実行する |
| `mashu admin merge-from SOURCE` | 別のマシンの DB の記録を、id と履歴を保ったまま現在の DB へ移行する。同じ名前の Project と topic は一つにまとめる。`--apply` を付けるまでは件数を表示するのみ |

## 環境変数

| 変数 | 役割 |
|---|---|
| `MASHU_DATABASE_URL` | 接続先の PostgreSQL。未設定または既定と同じ `dbname=mashu` なら `~/.config/mashu/database-url` の一行を読み、それも無ければ `dbname=mashu` |
| `MASHU_DATABASE_URL_FILE` | 上の接続文字列のファイルの場所を差し替える |
| `MASHU_AGENT` | MCP server が記録する agent の名前。`serve --agent` と同様 |
| `MASHU_PUBLIC_URL`、`MASHU_AUTH_SECRET`、`MASHU_LOGIN_PASSWORD`、`MASHU_HTTP_TOKEN` | `serve --http` の公開 URL、署名の鍵、OAuth のパスワード、固定の bearer token。[リモートから接続する](setup.ja.md#リモートから接続する)を参照 |
| `MASHU_VAULT_ROOT` | Obsidian の vault の絶対パス。topic の source の解決と、`knowledge_read` の読む先に使用 |
| `MASHU_DRIVE_FOLDER_ID` | `knowledge_read` が読む Google ドライブのフォルダの ID。設定すると `MASHU_VAULT_ROOT` より優先する |
| `MASHU_BANNED_PATTERNS` | 書き込みを拒否する禁止パターンのファイルの場所。検査の仕組みは [Memory 仕様](memory.ja.md) に記載 |
| `MASHU_GUARD_ACTIONS` | PreToolUse hook が action を判定する規則のファイルの場所。既定は `.mashu-guard-actions` |
| `MASHU_EXE` | デスクトップアプリが起動する `mashu` の実行ファイル |
| `MASHU_TEST_DB` | テスト用の DB の名前。既定は `mashu_test` |
| 容量・字数・ruling 上限系（13 変数） | 容量、本文の字数、Task ごとの ruling の件数と字数の既定値を差し替える。DB の `setting` テーブルに値がある上限には無効（下の一覧を参照） |
| `MASHU_TASK_LEASE_DAYS` | Task の lease（活動期限）の日数。既定は 14 |
| `MASHU_MATCH_THRESHOLD` | 重複や類似を判定する trigram の類似度の閾値。既定は 0.45 |

<details>
<summary>容量・字数・ruling 上限の既定値を差し替える環境変数（13 変数）</summary>

以下の環境変数は既定値のみを差し替える。DB の `setting` テーブルに値がある上限には無効である。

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
