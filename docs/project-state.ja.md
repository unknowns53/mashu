# Mashu Project State 仕様

[English](project-state.md) | 日本語

Project State は、複数のセッションにまたがる作業について、現在の状態、User の決定および成果物の所在を記録する。

Memory の schema と承認の条件については [Memory 仕様](memory.ja.md) を参照。

[README](../README.ja.md) | [Memory 仕様](memory.ja.md) | [接続と設定](setup.ja.md) | [使い方](usage.ja.md) | [リファレンス](reference.ja.md)

## 目次

- [作業状態を記録する目的](#1-なぜ-project-state-を持つか) / [Memory との違い](#3-境界の扱い) / [成果物の参照](#4-成果物の参照)
- [Project](#51-project) / [Task](#52-task) / [Current State](#53-current-state) / [Ruling](#54-rulinguser-の裁定) / [Checkpoint](#56-checkpoint)
- [Task の終了](#6-task-の終了) / [活動期限](#7-activity-lease) / [配信量](#8-bootstrap-と-token-budget-の統合) / [書き込み](#9-書き込み規律)
- [MCP tool](#121-mcp-tool) / [CLI とアプリ](#122-cli) / [スキーマ](#13-スキーマ) / [不変条件](#14-不変条件) / [評価指標](#15-評価指標)

## 1. なぜ Project State を持つか

例えば「この化合物だけ `_reopt2` が最終構造」という情報は、計算をやり直せば変わる。パイプラインの置き場所も同様である。これらを Memory に登録した場合、User がその都度改訂または廃止しなければ、既に古くなった情報が新規セッションに配信され続ける。

一方、複数のマシンや CLI で作業すると、試行した条件や方針の決定理由は、git の履歴、リポジトリ内の文書、Obsidian、過去の会話等に分散する。セッションを開き直すたびにこれらを調べる必要がある。

そこで、作業を再開するために必要な情報を Task ごとに管理する。再開時の誤認による事故の報告は少ないため、古い情報に起因する事故（stale-state incident）の件数と再開に要する作業量を評価対象とする（15 節）。

作業日誌に追記する形式では、履歴が長くなるほど再開時に読み込む量が増加する。このため、現在の状態と履歴は分けて保存する。

## 2. 二種類の情報

Mashu 内には保存目的の異なる二種類の情報が存在する。

```text
Mashu
├── Memory          忘れると実害が出ることが実証された恒久知識（docs/memory.ja.md）
└── Project State   現在の作業状態・試行・判断・成果物参照（本書）
```

Memory と Project State を共通の型（`type = memory / task / state` 等）に統合しない。各項目が示す時点は以下のように異なる。

| 情報 | 意味 |
|---|---|
| Memory | 今後も守るべき |
| Current State | この日時にそうであると最後に確認された |
| Ruling | User がこの日時にこう決めた（User の言葉つき） |

## 3. 境界の扱い

Memory と Project State はリポジトリ、PostgreSQL、migration、MCP server、CLI（`mashu`）、Project / Route、bootstrap、event_log を共有する。配信量の管理、個人情報（PII）の検出と拒否、短縮 ID の解決も共通である。

一方、登録や廃止の条件が異なるため、テーブルと lifecycle はそれぞれ独立させる。

<details>
<summary>Memory と Project State の比較</summary>

| | Memory | Project State |
|---|---|---|
| 主目的 | 恒久的な失敗防止 | 作業の継続 |
| 登録の根拠 | 事故の報告または User の明示指示 | 作業の発生 |
| 主な書き手 | User の直接操作、または明示指示を受けた agent | agent |
| 決定境界 | agent 独自の案は pending。明示指示の実行は出所を記録するが、server は真正性を認証しない | 日々の state 更新に都度の承認は不要 |
| 寿命 | 原則恒久 | 短い |
| 更新 | 稀 | 頻繁 |
| 古くなることへの対策 | 採用時の審査と廃止 | 活動期限を過ぎると配信停止 |
| bootstrap | 全量 push | active Task の索引 card のみ。Current State 全文は `task_get` |
| 履歴 | revision | ruling と終了（定着・上書き・取り下げ）、close 時の checkpoint |
| 終了 | retire / replace / restore。理由と retire の種類（`retirement_kind`）を記録 | close（User）/ dormant（lease） |

Project State から Memory への昇格経路は作らない。作業中に恒久規則が見つかったなら、それは通常どおり `pain_report` の実証経路か、User の明示指示による `memory_admit` を通る。

</details>

### 3.1 信頼境界 — 明示指示と Project State の継続更新

Memory の採用・廃止・置換・復帰について、agent 自身の判断による変更は提案として記録し、承認を待つ。User の明示指示がある場合、廃止・復帰・配信先の変更はその場で実行できる。新規採用と置換には、さらに「エージェントの承認」を有効にする必要がある（[Memory 仕様](memory.ja.md#41-昇格admission) 4.1 節）。

指示は `user_instruction` として記録し、実行者（actor）は agent とする。原文と会話参照は監査用であり、サーバーは指示の真正性を検証できない。agent の有用性判断や confidence、User が反対しなかったことを承認とみなさない。

Project State では、User の裁定（5.4 節）の記録には User の言葉を必要とする。Current State は更新頻度が高いため、更新ごとの承認は不要とする。

次のセッションには、Task 名、goal、status、指定された phase および詳細の件数を記載した card を配信する。approach、open questions、blockers、next actions の本文は `task_get` で取得する。

agent が更新を忘れた場合や誤った情報を記載した場合に備え、以下の制限を設ける。

1. bootstrap card と Current State 全文には、それぞれ保存時に上限を適用する（5.3 節）。
2. 活動期限（Activity Lease）を過ぎた Task は配信しない（7 節）。
3. card に最終確認日を明記する。作業に着手する前に、完全な `task_id` を指定して `task_get` を実行する。

最終確認日以降に行われた作業が Current State に反映されている保証は無い。日付が古い場合はリポジトリや成果物を確認する。この指示は bootstrap と MCP server の instructions の両方に記載する。

## 4. 成果物の参照

git、Obsidian、リポジトリ内の文書、実験データ等は、それぞれの保存先を原典とする。例えば、変更内容とその根拠は以下のように記載する。

```text
result:   parser の error handling を実装
evidence: git commit 9d12f5a
```

diff、コード本文、ログ等は複製しない。各項目には文字数の上限を設ける（5.3、5.4 節）。

## 5. Project State subsystem

構成要素は Project、Task、Current State、Ruling、Checkpoint、Artifact Reference の六つである。

### 5.1 Project

Task の所属単位であり、そのフォルダで開いたセッションに届く規則と Task card の境界でもある。通常は repository または研究単位に対応する。Task は `task.project_id` で Project を指す。

active Task card はその Task の Project のセッションにだけ配信し、unrouted session には配信しない。

どの route にも当たらないフォルダのセッションには、bootstrap の `project_instruction` で、Project の規則と Task card が届いていないことと、`session_bootstrap` に `project` を渡せば読めることを返す。チャットのゲートウェイのように、サーバをどの Project のフォルダでもない場所で起動するクライアントのためである。名指しした Project は引き継がれないので、`project` を取るほかの tool にも渡す。「無視するフォルダ」はユーザーが選んだ結果なので、この文を返さない。CLI の `mashu bootstrap` もこの文を出さない。SessionStart hook がその出力の前に「session_bootstrap は済んでいる」と書くからである。

`task_create` は `project` を省くと、セッションの cwd が属する Project に Task を置く。デスクトップアプリの作成フォームと `mashu project --add <name> --folder <path>` は、Project と、そのフォルダから Project への route を同じ transaction で登録する。フォルダの追加と「無視するフォルダ」への登録も含めて、そのフォルダが別の Project か無視の側に属していれば上書きせずに拒否する。保管された Project の Task は reopen を拒否する。open に戻しても書き込めないからである。Current State 全文は Project にかかわらず、Task ID を指定した `task_get` にだけ返す。

### 5.2 Task

Task は複数のセッションにまたがる作業の単位である。例えば「schema 実装」「文献調査」「ポスター改稿」等を指す。

保存される status は `open` / `closed` の二つだけである。active と dormant は保存されず、lease から導出する（7 節）。

`task_search` で既存の Task を見落とした場合に同じ作業が二重に登録されるのを防ぐため、`task_create` は作成前に open な Task（dormant を含む）の名前と goal を pg_trgm で照合する。類似度が閾値以上の場合は候補を返し、既存の Task を継続するか、明示的に新規作成するかを agent に選択させる。

### 5.3 Current State

Current State は Task の現況を記録する。更新時には該当する項目を置換し、過去の記述を残さない。

置換はフィールドごとに行う。渡したフィールドは丸ごと置き換え、省いたフィールドは前の値を保ち、空文字か空リストを渡したフィールドは空になる。フィールドの中身へ継ぎ足すことはしない。goal と approach はめったに変わらないので、全フィールドの送信を求めると、status だけを書き換えるつもりの呼び出しが、エラーを出さずにこの二つを消してしまう。

```text
goal / approach / status_text / phase / open_questions / blockers / next_actions / updated_at / updated_by
```

phase は作業がいまどの段階にあるかを `planned`・`working`・`verifying`・`waiting_user`・`waiting_external`・`blocked` の一語で示す。lifecycle（open / closed と active / dormant）、close proposal、blockers とは独立で、どの値からどの値へも変えられる。省けば前の値を保ち、空文字で未指定へ戻り、列挙外の値は拒否する。この列が無いときに書かれた state と、誰も指定していない state は NULL（未指定）であり、Mashu は推測で埋めない。agent は checkpoint の記録時に、作業を離れる時点の phase を指定する。段階が不明な場合は省略する。phase の変更のみを目的とした checkpoint は不要である。close しても値は残すが、closed Task の表示には出さない。close で固定する checkpoint は phase を持たない。

上限を超過した場合は DB または service 層で書き込みを拒否する。

```text
goal             80 chars
approach        500 chars
status_text     120 chars
open_questions  最大 5 件 × 300 chars
blockers        最大 5 件 × 300 chars
next_actions    最大 5 件 × 300 chars
bootstrap card  200 estimated tokens / Task
full detail     800 estimated tokens / Task
```

goal と status は Project の各セッションに配信するため、他の項目よりも上限を小さくする。status には現況を 1〜2 文で記載する。作業履歴は git log、コミットやパスは Artifact Reference、残りの作業は next_actions を参照する。

文字数の制限は書き換える項目にのみ適用する。上限の引き下げ後、他の項目の更新に伴って既存の記録の修正が必要になることを避けるため、DB の CHECK 制約は 0004 の上限を維持する。

上限の値は実測に合わせて変えてよい。bootstrap card は Task 名・goal・status・phase（指定時のみ）と、approach / open questions / blockers / next actions が存在することを示す件数だけから作る。full detail は全フィールドを含むが常時配信しない。長文が必要なら原典を Artifact Reference に置く。

<details>
<summary>MCP の応答と上限超過時の内訳</summary>

`task_get` と MCP の `task_create` / `task_checkpoint` の成功応答は `card_tokens`・`card_limit`・`card_remaining`・`detail_tokens`・`detail_limit` を含む。card 上限を超えた書き込みは、`field`・`limit`・`actual`・`unit`・`over_by` と、card の token を Task 名・goal・status_text・phase（指定時のみ）・詳細件数・行 overhead に割り振った `breakdown` を構造化して返す。内訳の合計は card の token 数に一致するので、agent はどのフィールドを何 token 削れば通るかを試行せずに知れる。MCP の write がこの理由で拒否されたときは、本文を保存せず、拒否された書き込みの transaction とは別に `task_card_write_refused` を event_log に記録し、応答の `refusal_recorded` で記録できたかを示す。

フィールドごとの上限（文字数と件数）は、書き込みの前に全フィールドへかけ、超えたフィールドすべてを一度の拒否で `problems` と `over_limit`（`field`・`limit`・`actual`・`unit`）に並べて返す。一フィールドずつ拒否すると、agent は超えたフィールドの数だけ往復する。上限の値は MCP の Tool 説明にもコードの定数から載せる。

MCP で全文の state を返すのは `task_get` だけである。検索結果、重複候補、楽観チェックで返す現在の state、write の成功応答は card view、つまり goal・status_text・phase（open で指定時のみ）・詳細の有無と件数・`updated_at`・`updated_by` だけを返す。全文を write の応答で返すと、読んだつもりのない state が文脈に積もり、card と full detail を分けた意味が薄れる。

</details>

例外として、事故報告に伴う作業（9 節の `work`）は `append_next_action` で next_actions に 1 件追加する。報告時に既存の next_actions を読み込まずに、他の項目や既存の作業を保持できる。入力内容と容量は置換時と同じ条件で検査する。追記時にも `updated_at` を変更するため、追記前の状態に基づく置換は拒否される。

複数セッションが同じ Task を同時に更新しうる。`task_checkpoint` と User の state 編集は読み取り時の `updated_at` を添えて置換し、不一致なら拒否して現在の state を返す。この照合をせずに last-writer-wins で上書きすると、並行セッションの一方の作業が、何の記録も残さずに消える。

Task card の合計の上限は Project ごとに配信時に適用する（8 節）。作成時に適用すると、新しい Task の作成に先立って他の Task の終了を User に依頼する必要が生じるためである。

bootstrap には最終活動日時の新しい順に card を掲載する。上限に達した場合、残りは別枠で短縮 ID、名前、最終活動日のみを表示する。書き込み時の応答には `card_share` を含め、card が掲載されなくなった Task を `unseated` に示す。個々の card（200 token）と full detail（800 token）の上限を超えた場合は、内容を切り詰めずに書き込みを拒否する。

ただし、設定変更等により既存の card や full detail が上限を超えている場合、変更後も超過している項目は、それぞれの token 数が変更前より減少するときに限り保存できる。一度に上限内まで短縮できない場合を考慮している。

### 5.4 Ruling（User の裁定）

Task が Current State のほかに次のセッションへ渡すのは、User がその作業について決めたこと、退けたことだけである。

```text
ruling:              task_id / ruling / user_instruction (300) / created_at / created_by
ruling_withdrawal:   ruling_id / user_instruction (300) / created_at / created_by
ruling_settlement:   ruling_id / settled_in (500) / note (300) / created_at / created_by
ruling_supersession: ruling_id / supersedes_id / created_at / created_by
```

`ruling` は agent が User の決定を書き直した文、`user_instruction` は User の言葉の短い原文で、どちらも必須である。原文は Memory の `user_instruction` と同じく監査のための記録で、server は真正性を認証しない（3.1 節）。agent 自身の判断は ruling にならず、置き換え式の approach に書く。

<details>
<summary>裁定を User の決定に限定する理由</summary>

試行（attempt）や判断（decision）を agent が随時追記する形式では、測定を繰り返す Task で 1 日に十数件の記録が作成され、User が内容を確認しきれなかった。件数に上限を設けても、無関係な過去の決定を置換したり、複数の決定を 1 件にまとめたりする例があった。

また、agent が決定した測定条件と User の決定が同じ形式で `task_get` に表示され、次のセッションで合意済みの仕様と解釈されることがあった。一方、試行内容の確認にはセッションログが利用されていた。このため、試行錯誤の記録はセッションログとプロジェクトの文書に残し、裁定の対象を User の決定に限定する。

</details>

一つの Task が持てる有効な ruling の件数（`ruling_count`、既定 10）と、ruling 1 件の字数（`ruling_chars`、既定 120）は、設定画面の「配信」にある「配信量の上限」で変えられる。件数の上限を超える書き込みは、同じ書き込みで終了する（定着・上書き・取り下げ）数が足す数以上でない限り拒否する。上限は書き込み後の件数に掛け、件数を増やさない書き込みは上限を超えた状態からでも通す。User が上限を下げても、すでにある ruling は消さない。拒否は `ruling_cap_refused` として event_log に数える（15 節）。

**ruling の終了は三種類に分ける。**一つの ruling は最大一度しか終了できない（DB trigger と service 層で排他を強制する）。

- **取り下げ（`withdraw_rulings` → `ruling_withdrawal`）** — User が決定そのものを撤回したとき。取り下げる ruling ごとに、その ruling についての User の言葉を求める。同じ書き込みで足す ruling と同じ言葉を使った取り下げは拒否する。一つの指示で ruling を足し、関係のない ruling を追い出す形を防ぐためである。言葉が同じかどうかは、NFKC で正規化し、空白の連続を一つにし、前後の空白と末尾の句読点を除いて比べる
- **定着・完了（`settle_rulings` → `ruling_settlement`）** — 採択された仕様がコード・文書・スキル・Memory など外部の正本に落ちたとき、または一回限りの手順指示が完了したとき。移した先や完了の根拠を `settled_in`（commit・ファイル・文書・memory ID 等。ホームディレクトリは `~` 化）に必須で記録する。退けた案や未反映の制約はコードに痕跡が残らないため、文書に明記して参照先を付けない限り定着させない
- **上書き（`rulings[].supersedes` → `ruling_supersession`）** — 同じ Task の新しい ruling が古い ruling を更新するとき。新しい ruling 側に User の言葉が必須であり、新旧の因果リンクを保持する。新しい ruling 1 件が上書きできる古い ruling は 1 件までで、どれを上書きするかの関係そのものは Mashu には確かめられない。上限によって、一つの言葉で終わらせられる ruling の数を抑える

**`task_get` は有効な ruling をすべて、User の言葉つきで返す。**上限の件数までしか無いので切り詰めない。言葉を必ず並べるのは、ruling の文が User の言ったことより広い条件を含みうるからで、読む側が言葉と照らせることだけが、その広がりへの備えになる。`task_search` も ruling を User の言葉つきで探し、有効なものを先頭に、`status` と `settled_in` / `superseded_by` を添えて返す。閉じた Task や別の Task で User が決めた事項と、その定着先を引くためで、日本語の短い語には pg_trgm の類似度がほぼ 0 になるので、語をすべて含むかどうかで当てる。

**過去の attempt と decision は記録として残す。**行は消さず（append-only の trigger がある）、`mashu task show`・GUI・デスクトップアプリの Work で「裁定より前の記録」として読める。MCP は返さず、`task_get` は件数と読み方を `past_record` で示すだけである。`task_checkpoint` に `attempts` や `decisions` を渡す呼び出しは、それぞれの行き先（approach、プロジェクトの文書と artifacts、ruling）を示して拒否する。黙って捨てると、書いたつもりの内容が消える。

### 5.5 Artifact Reference

Mashu 外の正本への参照。

```text
task_id / kind / locator / label / created_at
```

kind は `git_commit` / `git_branch` / `file` / `document` / `obsidian` / `issue` / `dataset` / `log` / `url` / `other`。本文は保存しない。agent は `task_checkpoint` の `artifacts` として書く。参照は Task に結びつき、どの書き込みで作られたかは `task_state_replaced` の event が持つ（5.6 節）。

### 5.6 Checkpoint

agent が既存の Task の Current State を更新するには `task_checkpoint` を使用する。作業の終了時または中断時の状態、goal・approach・blockers の変更、User の裁定とその取り下げ、外部成果物の所在を記録する。試行結果、測定値、棄却した案、進捗や次の作業の逐次的な変更は commit やプロジェクトの文書に記載する。

指定した項目は置換し、省略した項目は以前の値を保持する。空文字または空リストで内容を消去する。`name` を指定した場合は重複照合の上、Task 名を変更する。

原則として、1 セッションにつき Task ごとに作業を離れる前の 1 回だけ記録する。検討途中の案が append-only の履歴に残らないよう、裁定はその時点でコードにも文書にも反映されていない User の決定に限る。実装済みの決定は commit を参照する。

記録後に User が新たな決定をする場合もあるため、2 回目以降の呼び出しに対する警告や拒否は行わない。実行回数を集計できるよう、書き込みの event に MCP server のプロセスごとの ID を session として記録する。

裁定と上書きは `rulings`（必要に応じて `supersedes` を指定）、定着は `settle_rulings`、取り下げは `withdraw_rulings`、外部成果物の所在は `artifacts` で指定する。

Current State の置換と履歴の追記は同一の transaction で実行する。書き込み前に文字数、件数、入力内容、kind、終了対象の整合性、楽観的排他制御の条件および容量を確認する。形式の誤りと上限の超過は全行、全項目についてまとめて返す。1 件でも拒否された場合、いずれの変更も保存しない。

呼び出しごとのスナップショットは参照される機会が少なく、変更内容も commit log と重複する。このため、`task_state_replaced` の event に任意の `what_changed` と、同時に記録した ruling・取り下げ・artifact の ID を残す。

スナップショットの保存は close のときだけ行う（6 節）。close は終了時点の Current State と、close の outcome と理由を what_changed に持つ checkpoint 行を一つ作る。

```text
what_changed / 保存時点の Current State / evidence (artifact 参照。close 以外で保存された既存の行だけが持つ) / created_at / created_by
```

Checkpoint は append-only の履歴であり、bootstrap には載らない。既存の行も消さず、`task_get` の `checkpoints` 展開と Work 画面で読める。`task_checkpoint` を実行しても Task は終了しない。

### 5.7 要約を永続化しない

セッションごとの要約、日報、進捗レポート等は必要に応じて Current State、Ruling、Artifact Reference から生成する。要約の重複を避けるため、生成物は Mashu に保存しない。

## 6. Task の終了

Task の完了を agent に推測させない。agent が「実装は完了したと思われる」と判断しても `closed` にはできない。User が最後の手作業をする、User が結果を見て判断する、agent が完了条件を誤認する、agent の担当範囲だけが終わる、といった誤判定の形があるからである。

```text
mashu task close                     決定の画面。open な Task を一覧し、1 件 1 打鍵、立っている提案はまとめて 1 確認
mashu task close <id>... --outcome   outcome: completed / abandoned / superseded
```

close 時は最終 checkpoint を固定して残し、Task を bootstrap から除外する。state のスナップショットを保存するのはこのときだけで、行は終了時点の Current State と、`closed as <outcome>: <理由>` の what_changed を持つ（5.6 節）。理由は提案と同じく 500 字までで、接頭辞を足して what_changed の上限 500 字を超える分は what_changed の写しだけを切り詰める。全文は task の close_reason と、`task_closed` の event の detail に残る。reopen は close_reason を空にするが、event の全文は残る。ruling / artifact と過去の記録は保持する。closed の再開は `mashu task reopen <id>`（User のみ）。

### 6.1 Close Proposal

Task の終了は User が決定する。agent は終了を提案できる。例えば 18 件の Task について終了の可否を判断する場合、User が各 Task の ID や outcome を 18 件分転記する必要は無い。

`task_propose_close` では outcome と理由を必須とする。提案によって Task の open / closed は変化せず、活動期限も延長しない。User が同じ outcome で終了し、理由を省略した場合は提案の理由を close_reason とする。outcome が異なる場合、提案の理由は使用しない。

提案時に `task_state.updated_at` を記録する。その後に state が更新された場合は「追い越された提案」と表示し、受理時に再確認する。

決定画面の `y` で、提案後に更新の無い Task を一括で終了できる。件数、各 Task の ID、名前、outcome を一覧表示し、一度だけ確認する。各 Task は個別に受理するときと同様、transaction 内で提案と state を再照合する。途中で失敗した場合は処理を中断し、終了済みの Task はそのまま残す。追い越された提案は個別に判断する。

## 7. Activity Lease

User が終了操作を忘れた場合にも古い状態を配信し続けないよう、Task には活動期限を設ける。期限を過ぎると配信を停止する。終了の判断は User が行う。

open な Task は `last_activity_at` と `active_until` を持つ。`task_checkpoint`、User による state の編集および `task touch` で活動期限を延長する。デスクトップアプリの休止（`task.pause`）は `active_until` を現在より前に設定し、その場で dormant にする。

既定の活動期限は 14 日である。計算のキュー待ちや査読待ちで数週間空く場合があるため、再開（reactivate）の頻度をもとに期限の妥当性を判断する（15 節）。

active / dormant は以下の条件で判定する。

```text
active  = open かつ now() <= active_until
dormant = open かつ now() >  active_until
```

bootstrap と Task 一覧の取得時に判定するため、状態を変更する常駐 worker は不要である。`task touch` で活動期限を延長すれば再開できる。

dormant の Task は bootstrap の対象外とする。履歴は保持し、検索と再開を可能とする。Current State には「Last known state as of YYYY-MM-DD」と最終確認日を表示する（3.1 節）。

例えば、README の修正後に User が Task の終了を忘れた場合、既定では 14 日後に配信が停止する。Task は open のまま残るので、後から作業内容を検索できる。

## 8. Bootstrap と token budget の統合

`session_bootstrap` は一箇所で全 persistent context を組み立てる。返す順序は

```text
1. Memory: always
2. Memory: 現在 Project
3. topic の見出し（名前・規則数・発動条件。本文は memory_list(topic=...) で読む）
4. active Task の bootstrap card（完全な Task ID と最終確認日時を明示）
5. Temporary Context
6. pending nomination 件数
```

approach / open questions / blockers / next actions の本文、および Ruling / Checkpoint / Ledger / dormant / closed は載らない。card は有効な ruling の件数だけを details に出す。

Task card は、再開する Task を選択するための索引である。Task 名、goal、status および指定された phase を表示し、approach、open questions、blockers、next actions は件数のみを示す。各 card には `task_get` に指定する完全な `task_id` を記載し、bootstrap には作業開始前に詳細を取得するよう明記する。

配信量の既定値は以下のとおりである。設定画面の「配信」にある「配信量の上限」で変更し、`setting` テーブルに保存する（[容量](usage.ja.md#容量)）。環境変数は既定値の変更にのみ使用する。

always は Memory、Memory・Task cards・Temporary は TOTAL、card 1 枚は Task cards と Task detail のいずれの上限も超えてはならない。また、Memory、Task cards、名前のみの行（card overflow）、Temporary の配分の合計が TOTAL を超える設定は保存できない。bootstrap で TOTAL に合わせて配信内容を削減する処理は行わない。

```text
TOTAL            4000 tokens
  Memory         2000（always は 800 まで。各 Project は always と合わせて 2000 まで。topic の見出しを含む）
  Topic body      800 / topic（非配信）
  Task cards      800 / session（200 / Task。新しい順に載せ、残りは名前だけを 200 まで）
  Task detail     800 / Task（非配信）
  Temporary       400
```

Memory と Task card の上限は独立しており、一方の未使用分を他方に加算しない。Memory は採用時に、Task card の合計は配信時に判定する（5.3 節）。`mashu status` には、active な card の合計が最大の Project の使用量と上限を表示する。

Memory の場合、未配信の規則の存在を agent が知らなければ、必要なときに参照できない。Task は card に ID が記載されているため、作業を再開する Task のみ `task_get` で詳細を取得できる。

guard（`docs/memory.ja.md` 5.2 節、action を持つ topic）は Durable Memory の配信機構であり、Project State はそこに使わない。

## 9. 書き込み規律

agent が記録する内容と MCP tool の対応は以下のとおりである。

```text
事故が発生した            → pain_report
User が記録を指示した     → memory_admit
次のセッションへ引き継ぐ  → task_checkpoint
```

`task_checkpoint` の `rulings` には、User がその作業について決定した事項を、User の言葉を添えて記載する。agent 自身の判断や調査結果は含めない。

事故の再発防止策は、継続して遵守する規則と、1 回の修正で完了する作業に区分する。

```text
規則の遵守が必要    → prevention_kind=rule（既定）。候補を作成し、User が採否を決定する
1 回の修正で完了    → prevention_kind=work。候補を作成せず、Task の next_actions に追加する
```

いずれの場合も事故を集計できるよう `ledger` に記録する。review は規則の採否を判断するためのものであり、確定・却下・保留のいずれも作業の実行には該当しない。このため、`prevention_kind=work` の記録からは候補を作成せず、以後の事故報告との照合に利用する。

Task の作成前でも事故を記録できるよう、`task_id` の無い `work` も受け付ける。この場合は Task に登録されていない旨を返し、`ledger` の `filed_task` を NULL として未登録件数を集計できるようにする。

checkpoint の記録を忘れた場合、次のセッションでは最終確認日を参照し、原典を確認する（3.1 節）。instructions や hook（Stop hook での通知等）で記録を促すが、強制はしない。

書き込み権限の全体は次のとおり。

<details>
<summary>agent と User がそれぞれ実行できる操作</summary>

| 書けるもの | agent | User |
|---|---|---|
| pain / nomination | ○ | ○ |
| task 作成・state・checkpoint・artifact | ○ | ○ |
| ruling の記録・上書き・取り下げ | User の言葉を引用する場合のみ | デスクトップアプリから追加・上書き・取り下げ可 |
| ruling の定着（`settle_rulings`） | 正本参照（`settled_in`）を添えるときだけ | デスクトップアプリから定着可 |
| task close / reopen | × | ○ |
| close proposal（提案のみ・決定ではない） | ○ | ○（取り下げ） |
| Memory admission / retire / replace / restore / redeliver | 明示指示どおりの実行、または pending proposal | 直接操作 |
| Memory revise | × | ○ |
| Temporary Context | × | ○ |
| Project / Route | × | ○ |
| Topic | 明示指示どおりの採用・配信変更に伴う作成のみ | ○（適用された redeliver / replace 提案でも作られる） |

</details>

## 10. 個人情報（PII）を含む入力の拒否

Memory と同じ検査（`redact.py`、commit hook と共用の禁止パターン。`docs/memory.ja.md` 4 節）を Project State の全書き込みに適用する。本名・所属・学籍番号・secret・token・ホームディレクトリを含む絶対パス。検査ファイルが読めないときは「合格」ではなく「検査できなかった」と報告したうえで書き込みを通す（`unchecked` の印が結果に付く）。artifact の `locator` は参照なので、Memory 側の参照と同じくホームディレクトリを `~` に書き換えてから検査する。

## 11. 自動処理は決定的なもののみ

LLM background worker や、利用頻度・経過日数・confidence による自律的な Memory の採用や retire は置かない。実行できるのは、明示指示に従った操作、登録済み Temporary Context の期限失効、承認済み置換に伴う旧 Memory の retire までである。その他の存在する自動処理は lease の導出判定・token count・hard limit・重複照合・orphan reference check であり、決定的である。「この Task は終わったように見える」という LLM 判定はしない。

## 12. インターフェース

### 12.1 MCP Tool

Memory 関連 Tool は `docs/memory.ja.md` 7.1 節に記す。`session_bootstrap` は Task card も返し（8 節）、`pain_report` は 9 節の二つの形を受けるため `prevention_kind`（`rule` 既定 / `work`）と `task_id` を取る。Project State 関連の Tool は次のとおり。

| Tool | 役割 |
|---|---|
| `task_create` | 重複照合つきの Task 作成（5.2 節） |
| `task_get` / `task_search` / `project_list` | 明示取得・検索 |
| `task_checkpoint` | agent が state を書く唯一の Tool。Current State（phase を含む）の置換と任意の Task 名変更（楽観チェック・重複照合・hard limit・予算判定つき）+ ruling の記録・上書き・定着・取り下げ、artifact の追記。state のスナップショットは保存しない（5.6 節） |
| `task_propose_close` / `task_withdraw_close_proposal` | 終了の提案と取り下げ（6.1 節） |

有効な ruling は `task_get` が常に返し、artifact と close の checkpoint は `task_get` の展開引数として提供し、Tool 数の増殖を避ける。全文の state を返すのは `task_get` だけで、他の Task 系 Tool は card view と予算を返す（5.3 節）。**`task_close` は agent 用 MCP に置かない。**提案は close ではないので `task_propose_close` はこの禁止に触れない。

### 12.2 CLI

<details>
<summary>Task 関連の CLI コマンド</summary>

```text
mashu                           人向け dashboard。Attention / Memories / Work / Settings を開く
mashu gui                       Task を含む一覧の読み取り専用ブラウザ表示（docs/memory.ja.md 7.2 節）
mashu desktop-backend           デスクトップアプリの子プロセス。Task と Project の操作を Work と close の画面と同じ関数で行い、配信プレビューは記録を残さない（docs/memory.ja.md 7.2 節）
mashu task list [--dormant] [--closed]
mashu task show <id>            state・履歴・artifacts を全文
mashu task create / touch <id>
mashu task close                決定の画面（引数なし）
mashu task close <id>... [--outcome ...] / reopen <id>

mashu pain --prevention-kind {rule,work} [--task <id>]   9 節の二つの形
```

</details>

dashboard は Attention / Memories / Work / Settings & health の四領域を持ち、各画面から戻るたびに件数を再集計する。Attention は review、close proposal、dormant Task を扱う。Work は active / dormant / closed Task と Project を閲覧・検索し、Current State、proposal、全履歴、artifact を表示する。User は Task の create / touch / close / reopen（デスクトップアプリでは休止も）に加え、open Task の名前・所属 Project・Current State と Project の名前を編集できる。編集入力は現在値を入力バッファへ入れて開き、全文の再入力ではなく既存値の部分修正として扱う。現在値を人が訂正する経路であり、ruling・checkpoint・artifact と過去の記録は編集しない。Settings & health は status、現在の cwd に対する bootstrap preview、Project と route の作成・編集・削除、配信量の上限、エージェントの承認のオンオフ、migration を扱う。

Work の `c` は選択中の Task だけを同じ close decision screen で開く。専用一覧、Work、CLI の `task close <id> --outcome ...` は、明示 outcome と proposal acceptance を別操作にする。proposal acceptance は画面に出した proposal と state を transaction 内で再照合する。stale 確認は proposal を受理するときだけで、reason の入力中に Ctrl+C を受けたら変更しない。

**裏摩周（Uramashu）** は、未完了の Task を Project と最終更新日で一覧する任意のツールである。点は各 Task の最後の更新を示す。Project を選択するとその一覧を、日付のセルを選択するとその日に最終更新した Task を表示する。

ソースは同じリポジトリに置く。実行ファイルは本体の wheel・デスクトップアプリ・自動更新には含めず、GitHub Releases の `uramashu.pyz` として配る。

**デスクトップアプリ**では、「設定」→「一般」の「裏摩周（Uramashu）」で「インストール」を選択すると、実行中の Mashu と同じ版（beta を含む）の `uramashu.pyz` を取得する。取得先は `https://github.com/<owner>/<repo>/releases/download/v<version>/uramashu.pyz` で、`tools/update.sh` と同じく GitHub の origin があればそこを、なければ公式リポジトリを使う。取得中はほかの要求も待つ。ダウンロードは 8 MiB、約 30 秒を上限とする。手元にある `.pyz` は「ファイルから…」で選べる。

どちらの経路でも、アーカイブの `__main__.py`（256 KiB まで）と実行中の checkout の `uramashu/__main__.py` を改行を LF に揃えて照合する。完全一致した場合に限り、その内容を `~/.config/mashu/addons/uramashu.py` に原子的に保存する。照合できない場合や取得に失敗した場合は既存の導入を残す。「アンインストール」はこのファイルだけを消す。DB と手元の `.pyz` は変わらない。

導入済みで照合が通る間だけ、左のナビの「作業」と「設定」の間に「裏摩周」が現れる。導入と削除は再起動なしで反映する。起動時の確認は DB に接続せず、非対応の backend ではナビに出さない。更新で照合が通らなくなったら設定から再インストールできる。

デスクトップアプリではナビの右側全体に一覧を表示する。「進行中」「休止」の切り替えと検索で表示対象を絞り込める。各 Project の右に「以前」と直近 15 日分のセルを配置し、点の色と形で phase を示す。一覧に表示中の Task について、障害と未解決の質問を Project ごとに集計する。障害の件数には赤い停止標識、未解決の質問数には黄土色の吹き出しを添え、0 件の欄は空欄とする。ウィンドウ幅が 860 px 以下の場合は Project 名の下にセルを配置する。

初期表示では全行を閉じておく。Project 名を選択すると全件、セルを選択すると該当する Task のみを、選択した行の直下に最終更新日順（降順）で表示する。別の行を開くと元の行は閉じる。同じ箇所の再選択または Esc で詳細を閉じる。「作業で開く」で該当する Task に移動する。

`uramashu.tasks` は `tasks.task_list(cur, activity="open")` を読み、導入した `_task` で整形して返す。読み出すたびに保存したコードを checkout と照合し、照合したバイト列だけを実行する。Task 情報をファイルには書かない。

**単独で使う場合**は Mashu の checkout で `uv run python /path/to/uramashu.pyz` と実行する。`db.read_only` で読むだけで、自己完結の HTML を書き出してブラウザで開く（`--out`、`--no-open`）。再実行すれば現在の state で作り直す。HTML は Task の内容をそのまま含む私的なデータなので、既定の書き出し先は `~/.cache/mashu/uramashu.html` で、POSIX では所有者だけが読める。

短縮 ID の解決は Memory 側と同じ規則（表示される先頭 8 文字、4 文字未満と多重一致は候補を挙げて拒否）を共用する。

### 12.3 配送

`session_bootstrap` の二段配送（SessionStart フック + フック無しクライアント向け 2 行 shim）は `docs/memory.ja.md` 5.1 節に記す。task 系の規律（9 節の三行と、古い日付の state の裏取り）は server instructions が運ぶ。

## 13. スキーマ

Memory の 13 表と Project State の 12 表に、両者が使う 3 表を加えて 28 表。

```text
Memory:        project route ledger trace memory memory_project memory_revision topic
               nomination memory_change temporary_context temporary_context_project event_log

Project State: task task_state task_checkpoint task_close_proposal
               ruling ruling_withdrawal ruling_settlement ruling_supersession artifact_reference
               attempt decision decision_supersession（記録。もう書かない）

共通:          setting（User が変えた上限） schema_migration（適用済みの migration）
               oauth_code_used（交換済みの OAuth 認可コードの hash）
```

`task_state.phase` は 5.3 節の六値だけを CHECK で許す nullable な列で、既定値を持たない（0030）。

`ledger` は `prevention_kind` と `filed_task` を持ち（9 節）、CHECK が両者を結ぶ（`filed_task` が非 NULL なら `prevention_kind='work'`）。`ledger` の行は append-only なので、**提出先は行が書かれる前に決まり、後から書き込むことはできない**。矛盾した行を後から直す手段が無いことが、規約ではなく制約で持つ理由である。`ledger` の `ignored_task_id`、`ignored_decision_id`、`ignored_source`（有ったのに使われなかった知識の場所、15 節）は、decision だけを指す行を CHECK で拒む。`ignored_decision_id` は過去の decision を指す CLI 用の引数として残り、MCP の `pain_report` は受け取らない。`memory`、`memory_revision`、`nomination`、`temporary_context` の本文は、空白しか含まない値を CHECK で拒む。

表はすべて public に置き、PostgreSQL の schema 分離（`memory.*` / `project.*`）はしない。**境界はコードの module boundary で持つ**（`projects.py` / `tasks.py` / `task_history.py` に Project State のロジックを置き、Memory 側の module に混ぜない）。拡張は pg_trgm のみで、pgvector は導入しない。

並行書き込みは Memory と同じく advisory lock で直列化する。lock の対象は、Task 生成時の重複照合と生成の間、checkpoint（置換 + 履歴の追記）、close（スナップショットの保存 + 終了）である。lease に遷移が無い（7 節）ため、遷移の競合対策は不要である。

## 14. 不変条件

DB / service 層のテストで保証する。

<details>
<summary>テストで確認する条件の一覧</summary>

```text
Task lifecycle:
  ruling は User の言葉なしに記録・上書き・取り下げされず、定着には正本参照が必須で、一つの ruling は最大一度しか終了しない
  task_get は有効な ruling をすべて User の言葉つきで返し、終了した ruling や過去の attempt と decision を返さない
  agent は Task を close できない
  agent の close proposal は Task の status を変えない
  沈黙は Task を close しない（lease は dormant 導出までしかしない）
  dormant な state は現在の真実として配信されない
  Task card は日付なしで配信されない
  Current State 全文は card だけでは配信されず、着手前に task_get する

Memory:
  agent 独自の Memory change は pending proposal に留まる
  明示指示の実行では actor と承認根拠を別に記録する
  MCP の承認出所は監査用であり、会話の真正性を認証しない
  active な Memory には必ず evidence がある
  retire には理由と retirement_kind が必須で、conflict を種類に応じて扱う
  proposal version、対象 revision、conflict が変われば古い判断で適用できない

Bootstrap:
  active な Memory と active な Task card だけが push される
  topic は見出しだけが push され、本文は bootstrap に載らない。見出しの token は Memory の容量に含めて数える
  dormant / closed / 履歴は push されない
  総 token が hard cap を超えない
```

</details>

## 15. 評価指標

event_log から最低限次を測れるようにする。active / dormant Task 数、自動 dormant 率、reactivate 頻度、Task card と full detail の token 使用量、`task_card_write_refused` の件数と超過量、`ruling_recorded`・`ruling_settled`・`ruling_superseded`・`ruling_withdrawn`・`ruling_cap_refused` の件数、checkpoint の打たれた率、stale-state incident（古い state を信じて誤った作業が出た pain_report）、有った知識が使われなかった incident（Task の state や ruling、または指示ファイルや skill にあったのに、それを使わずに誤った作業が出た pain_report。`ignored_task_id` か `ignored_source` を渡すと `knowledge_unused` として数える）。

<details>
<summary>観測指標と解釈の一覧（15 項目）</summary>

| 観測 | 意味 |
|---|---|
| Task card が長文化する | goal / status が索引でなく日誌になっている。card 上限を較正する |
| `task_card_write_refused` が多い | card 上限が実際の書き方に対して狭いか、goal / status に詳細を書いている。内訳でどのフィールドが超過を生んだかを見る |
| full detail が長文化する | schema が広すぎるか、原典を Task に複製している。field 数・上限を見直す |
| active Task が増え続ける | lease が長すぎるか activity の定義が広すぎる |
| dormant から頻繁に reactivate される | lease が短すぎる（研究のリズムに合っていない） |
| User がほぼ close しない | dormant が機能していれば失敗ではない。close を lifecycle の必須条件と考えない |
| ruling の枠が数日で埋まる、`ruling_cap_refused` が多い | User の言葉という入口が効いていない。agent が細かな指示まで ruling にしていないか見る |
| ruling の文を User が「そんなことは言っていない」と訂正する | 狭い許可を広げて書いている。言葉と並べる提示が効いていない |
| 「前に試した」「前に決めた」の出し直しが増える | 試行と agent の判断を Mashu から外した判断が誤り。プロジェクトの文書やログから引けていない |
| プロジェクトの文書が同じ速さで同じ中身に膨らむ | 問題は置き場でなく書き手の動機にある |
| agent が state を記録しない | instructions / hooks を改善する。記録漏れは誤情報の自動生成より安全 |
| stale-state incident が起きる | 日付つき提示と裏取り規律（3.1 節）が機能していない。配信形式を疑う |
| 有った知識が使われなかった incident が起きる | 知識は届く場所にあったが、判断の瞬間に効いていない。Task なら ruling の書き方か、別の Task にある裁定を辿れないことを、指示ファイルなら文面か届き方を疑う。Memory に「そこを読め」という規則を足しても直らない |
| Memory nomination が大量になる | Project State の情報を Memory へ安易に昇格させていないか疑う |
| 再開の拾い直しが減らない | Project State そのものの誤りを疑う。1 節の動機が反証されたことになる |

</details>

新規セッションで card から継続する Task を選択し、`task_get` 1 回で作業を再開できることを目標とする。User が既に決定した事項の再提案、作業日誌の肥大化、古い card の継続的な配信を防止し、作業状態によって Memory の容量が制限されないようにする。

## 16. 非目標と、持たない機構

Mashu は、chat history の全保存・AI 日記・Git / Obsidian / Issue tracker の置き換え・document management・vector knowledge base・自律的な project manager・完了の自動判定・universal semantic memory のいずれでもない。

speculative extraction・Session End Extraction・LLM sweeper・pgvector・unified Knowledge Entity・未審査知識の配信・まとめて行う Review・stale の自動書き換え・agent の自律的な Memory の採用や retire・AI による Task 完了判定は持たない。明示指示に従う Memory 操作は `docs/memory.ja.md` 4.1 節の provenance を伴う。

## 17. 記録と配信の原則

Memory は根拠を確認して採用する。agent 独自の提案は pending とし、User の明示指示による操作は出所を記録する。指示の真正性は検証できない。

Current State は agent が更新し、最終確認日を付した card を配信する。全文は Task ID を指定して取得する。履歴は配信せず、外部成果物は原典を参照する。

Task の終了は User が決定する。活動期限を過ぎた Task は open のまま配信対象から外れる。
