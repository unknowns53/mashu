# Mashu の使い方

[English](usage.md) | 日本語

[README](../README.ja.md) | [接続と設定](setup.ja.md) | [リファレンス](reference.ja.md) | [開発](development.ja.md)

## 目次

- [操作画面](#user-が操作する三つの画面) / [Uramashu](#uramashu裏摩周) / [更新](#更新)
- [Memory の登録経路](#規則が-memory-になるまで) / [直接登録](#規則を直接登録する) / [事故の記録](#事故を記録する) / [review](#candidate-を-review-する)
- [配信](#配信の仕組み) / [容量](#容量) / [Topic](#topic) / [原典の指定](#topic-の原典source)
- [Project とフォルダ](#project-とフォルダ) / [Task の作成と再開](#project-と-task) / [Task の終了](#task-を閉じる)

## User が操作する三つの画面

以下の三つの画面は同じ DB を参照する。

| 画面 | 起動 | できること |
|---|---|---|
| デスクトップアプリ | トレイに常駐するアプリを開く | TUI と同じ操作をすべてウィンドウの中で行う。review を待つものが増えると OS の通知を出す |
| TUI | 引数なしの `mashu` | review、Memory と Task の閲覧と編集、設定 |
| ブラウザの一覧 | `mashu gui` | Memory、Task、review 候補の閲覧のみ |

<details>
<summary>デスクトップアプリの各画面でできること</summary>

| 画面 | できること |
|---|---|
| 判断待ち（Inbox） | candidate、Memory change proposal、close の提案を一覧に並べる。candidate の採用、却下、保留と文面の編集、proposal の適用、却下、取り下げ、close の提案の受け入れ。topic へ採用するときは、その場で新しい topic を作成できる |
| メモリ（Memory） | active と retired の Memory、Temporary Context、Topic の一覧と検索。根拠と revision の表示。直接の登録、本文と理由の編集、配信先の変更、retire と復元、Temporary Context との相互変換 |
| 作業（Work） | active、dormant、closed の Task と Project。Task の作成、編集、lease（活動期限）の延長、休止（その場で dormant にする）、close、reopen と、Project の作成、編集、削除、フォルダの追加と削除。Project は作成時にフォルダも登録できる。検索欄に ruling や decision の ID（先頭 8 桁でよい）または語を入力すると、選んだ Task の詳細の中で一致した項目と Current State の欄に色が付き、畳まれた項目は開いて、最初に一致した項目まで表示が移る |
| 設定（Settings） | 「状態」（容量、件数、知識があったのに起きた失敗）、「配信」（Bootstrap preview と配信量の上限）、「フォルダ」（Project の割当と、どの Project にも属さない「無視するフォルダ」の編集）、「一般」（エージェントの承認のオンオフ、ログイン時の起動、表示の言語）、「更新」（バージョンと更新、migration の適用） |

メモリの「記録一覧」（Ledger）では、事故報告、直接登録した規則、User の指示、agent の置換案等を検索できる。設定の「記録件数」には、直近 30 日間に追加されたすべての記録を集計して表示する。

</details>

Ledger、Memory の revision、Task の ruling と checkpoint と artifact、過去の attempt と decision、event_log は履歴であるため、どの画面からも編集できない。

<details>
<summary>各画面の詳細操作と制約（デスクトップアプリ・TUI・ブラウザ一覧）</summary>

**デスクトップアプリ**

編集は、詳細の表示をその場で入力欄に変えて行う。⌘/Ctrl + Enter で保存し、Esc で取り消す。一覧は ↑↓ または j/k で移動し、`/` で検索欄へ移る。retire した規則を書き戻す操作、類似した Task がある中での Task の作成、削除、migration の適用は、理由や候補を表示して確認してから実行する。Bootstrap preview は入力したディレクトリで開くセッションに配信される内容を示す。TUI の preview と異なり、配信の記録は残さない。設定の「状態」にある「知識があったのに起きた失敗」は、メモリ、タスク、指示ファイルに知識があったのに起きた失敗を新しい順に並べ、知識があった場所と、同じ場所が名指された件数を示す。メモリとタスクはそこから開ける。ウィンドウを閉じてもトレイに残り、トレイのアイコンまたは macOS では Dock のアイコンを押すと再び開く。終了するときはトレイのメニューの Quit を使用する。設定の「起動」で「ログイン時に起動」にチェックを入れると、ログインのたびにアプリが起動する。表示の言語は日本語と英語を切り替えられる。CLI と TUI の文言は英語のみである。

**TUI**

TUI は四つの領域（Attention、Memories、Work、Settings & health）を持ち、デスクトップアプリとほぼ同じ操作を行える。矢印または j/k で移動し、Enter で開き、Esc または ← で一段戻る。`q` はどの画面からでも Mashu を終了し、`?` はその画面のキー説明を表示する。`e` で編集欄が開くので、その場で修正して Enter で保存する。`VISUAL` または `EDITOR` を設定していれば、そのエディタで開く。

**ブラウザの一覧（`mashu gui`）**

ブラウザの一覧は 127.0.0.1 で開き、端末の幅に収まらない一覧を、本文を省略せずに一画面に並べる。Memory は status、配信先、Project、topic、本文の部分一致で、Task は状態と Project で絞り込める。採用や編集はできない。GET と HEAD 以外の要求は 405 で拒否し、ページを生成する DB の transaction も READ ONLY にしている。

~~~bash
mashu gui
mashu gui --port 8700 --no-open
~~~

</details>

## Uramashu（裏摩周）

複数の Project の作業状況を一覧するための追加機能である。設定の「一般」にある Uramashu の「インストール」を選択すると、使用中の Mashu と同じ版を GitHub Releases から取得し、左のナビゲーションに Uramashu が追加される。取得済みの `uramashu.pyz` を使用する場合は「ファイルから…」を選択する。

点の位置は各 Task の最終更新日、色と形は作業の段階を示す。Project 名を選択すると未完了の Task 全体、日付のセルを選択するとその日に最終更新した Task を表示する。「作業で開く」で該当する Task を編集できる。

同じ設定画面の「アンインストール」で削除できる。Task と手元の `.pyz` は削除されない。

## 規則が Memory になるまで

Memory は、対象の規則をすべて配信できる量に制限する。配信された規則を agent が遵守しなかった場合は、`violated_memory_id` で該当する規則を指定し、再発の件数を集計する。hook や validator で誤った操作を防止できる場合は、その方法を優先する。

規則の登録経路は以下の三つである。

1. agent が事故を報告する。誤った作業が実行されたとき、agent は `pain_report` で、何が起きたかと、防ぐための規則を Ledger に記入する。規則がまだ無ければ candidate（採用を待つ候補）が作成され、User が review で採用か却下を決定する。
2. User が会話の中で「覚えて」と言う。agent は `memory_admit` に本文と指示の原文を渡す。既定では candidate が作成されるのみで、User が review で採用するまで Memory にはならない。agent が引いた原文と会話の参照は、candidate の根拠として review に表示される。デスクトップアプリの設定の「エージェントの承認」、TUI の Settings の General、`mashu approval on` のいずれかでオンにすると、agent はその場で Memory にする。CLI でオンにするには端末での確認が必要なため、agent が自分のシェルから実行してもオンにはならない。
3. User が直接登録する。CLI の `mashu remember`、デスクトップアプリ、TUI のいずれかで登録すると、review を経由せずに Memory になる。

`pain_report` が candidate を作成しないケースもある。一つは、規則が既に配信されていたのに遵守しなかった場合である。agent はその Memory を `violated_memory_id` で指し、Mashu はこれを配信の失敗の疑いとして記録する。もう一つは、Task の記録や、CLAUDE.md、skill に記載されていたのに活用されなかった場合である。agent はその場所を `ignored_task_id` または `ignored_source` で指し、Mashu は新しい規則を作成せずに件数のみを数える。件数は `mashu status` の `unused` の行に表示される。いずれの場合も、規則の配信方法に問題があると考える。

既存の Memory の廃止、復帰、配信先の移動は、User の明示的な指示があれば agent がその場で適用する。置換は、「エージェントの承認」がオンのときのみその場で適用し、オフ（既定）のときは変更案として置いて User の review を待つ。agent が自分で考えた変更は変更案（proposal）として置き、User が review で適用か却下を決定する。

## 規則を直接登録する

本文は該当するすべてのセッションに配信されるため、規則のみを本文の上限（既定 120 字）以内で記入する。理由、測定値、日付、経緯は `--why`（500 字まで）に渡す。`--why` は Ledger に根拠として残り、`mashu show` で読めるが、セッションには配信されない。

~~~bash
mashu remember "Run migrations before restarting the service"
mashu remember "Run migrations before restarting" --why "a restart against an old schema broke the API"
mashu remember "Deploy from the release branch" --project deployment
mashu remember "Keep the win rate between 40 and 60 percent" --topic difficulty
~~~

配信先は、何も指定しなければ always、`--project` を指定すれば project、`--topic` を指定すれば topic になる。`--project` を繰り返すと、その規則は指定したすべての Project に配信される。配信先の違いは[配信の仕組み](#配信の仕組み)に記載する。

期限付きの条件は `--until` で Temporary Context として登録する。review は不要で、期限が来ると無効になる。期限は最長 14 日で、`--until` は `--project`、`--delivery`、`--topic`、`--force`、`--why` と併用できない。TUI の Memories で `c` を押すと、always または project の Memory と Temporary Context を相互に変換できる。複数の Project に配信される Memory と Temporary Context は、配信先の Project をすべて保ったまま変換される。topic の Memory は発動条件を失うため変換できない。

~~~bash
mashu remember "The staging host is down" --until 2d
~~~

## 事故を記録する

デスクトップアプリでは、メモリの「記録一覧」で「追加」を選択する。「事故を記録」画面で、何が起きたかと再発防止策を記入する。

agent が `pain_report` で記録する内容は、CLI の `mashu pain` からも記入できる。記録するのは、知識が無かったために誤った作業を実際に行った incident のみである。同じことを調べ直しただけの手間は記録しない。

| オプション | 使用する場面 | 結果 |
|---|---|---|
| なし（`--prevention-kind rule`） | 記録しておくべき規則が無かった | `--prevention` が candidate の本文になる。本文の上限（既定 120 字）までで、経緯は `--what` に記入する |
| `--prevention-kind work --task TASK` | 一度修正すれば済む | candidate を作成せず、その Task の next actions に記入する |
| `--violated MEMORY` | 配信された Memory が遵守されなかった | candidate を作成せず、配信の失敗の疑いとして記録する |
| `--ignored-task TASK` | Task の state や ruling に記載されていたのに活用しなかった。過去の decision が一つに絞れるときは `--ignored-decision` も添える | candidate を作成せず、活用されなかった知識としてカウント |
| `--ignored-source FILE` | CLAUDE.md、AGENTS.md、skill に記載されていたのに活用しなかった。場所は `~` またはリポジトリからのパス、あるいは `skill <name>` で記入する | 同上 |

<details>
<summary>事故の種類別の記入例</summary>

~~~bash
mashu pain --what "Deployed twice" --prevention "Check the release ledger"
mashu pain --what "Deployed twice" --prevention "Check the release ledger" --violated 5e6f7a8b
mashu pain --what "Re-proposed a settled change" --prevention "Weigh the task rulings" --ignored-task 1a2b3c4d
mashu pain --what "Bad export" --prevention "Validate the manifest" --prevention-kind work --task 1a2b3c4d
~~~

</details>

`--prevention` が既存の active な Memory と類似している場合（pg_trgm の類似度が 0.45 以上）も、candidate を作成せず配信の失敗の疑いとして記録する。日本語の換言はこの類似度では検出できないため、遵守されなかった規則が分かっているときは `--violated` で明示する。

## candidate を review する

引数なしの `mashu review` は TUI を開く。

<details>
<summary>候補の採用、却下、変更案の適用例</summary>

~~~bash
mashu review                      # TUI で candidate を一件ずつ判断する
mashu review --list               # 一覧のみ表示する（--all で保留中のものも表示）
mashu review --admit 1a2b3c4d --version 3 --delivery project --project deployment
mashu review --decline 1a2b3c4d --reason "Too specific to one run"
mashu review --changes            # Memory change proposal を TUI で判断する
mashu review --apply-change 1a2b3c4d --version 2
~~~

</details>

TUI では `y` で採用して配信先を選び、`e` で本文を修正し、`r` で却下し、`s` で保留する。保留は candidate を pending のまま一時的に一覧から隠す操作で、隠したものは `d` で表示できる。容量を超えて採用できなかったときは、`e` で本文を短縮してから `y` をやり直す。

コマンドで採用するときは、一覧で読んだ version を `--version` に渡す。参照した後に candidate が変わっていれば拒否され、pending のまま残る。

## Task を閉じる

Task を close できるのは User のみである。agent は終了したと判断したら `task_propose_close` で理由付きの提案を置き、User がそれを受け入れるか、自分で outcome（completed、abandoned、superseded）を選んで閉じる。

~~~bash
mashu task close                  # open な Task と close の提案を一覧する画面を開く
mashu task close 1a2b3c4d --outcome completed --reason "Merged and released"
mashu task close 1a2b3c4d 5e6f7a8b --outcome superseded
mashu task reopen 1a2b3c4d
~~~

引数なしの `mashu task close` の画面では、提案のある Task が先頭に並ぶ。Enter で選択中の提案を受け入れ、`c`、`a`、`s` で outcome を自分で選び、`y` で一覧にあるすべての提案をまとめて受け入れる。提案のあとで Task の state が書き換わっていた提案（◌ の印）は、まとめての受け入れから外れ、一件ずつ確認してから受け入れる。

## 更新

アプリは起動時と一日ごとに origin のリリースのタグを確認し、アプリまたは checkout より新しい正式版があれば、ナビゲーションの下に通知を表示する。設定の「バージョン」の「更新」を押すと、backend を止めたまま以下の作業を順に実行する。

1. checkout の main をそのタグまで fast-forward する
2. `uv sync --extra mcp` と `mashu admin migrate` を実行する
3. アプリを GitHub Release の配布物で入れ替えて、再起動する

Windows では、MCP server を `mashu.exe` で登録した agent のセッションが開いていると `uv sync` が失敗するため、そのセッションを閉じてから更新するか、[MCP server を登録する](setup.ja.md#windows-の登録)の手順で `python.exe` から登録し直す。

同じ更新はスクリプトでも実行できる。checkout で以下を実行すると、上記の 3 段階を同じ順に実行し、最後にアプリを再起動する。アプリは、Mac では `/Applications/Mashu.app` を置き換え、Windows ではインストーラで再インストールする。スクリプトは、ダウンロードした配布物を Release の `SHA256SUMS` と照合してから使用する。

| 導入対象 | macOS | Windows |
|---|---|---|
| 最新の正式版 | `tools/update.sh` | `tools\update.ps1` |
| プレリリースを含む最新のリリース | `tools/update.sh --pre` | `tools\update.ps1 -Pre` |

<details>
<summary>更新の条件・ログ出力・プレリリースの扱い</summary>

- checkout で Git の追跡対象に未コミットの変更があるとき、main 以外のブランチにいるとき、main にタグに無いコミットがあるときは、何も変更せずに理由を示す。文書だけの変更も対象になる。途中で失敗しても、もう一度「更新」を押せば続きから進む。
- 手元でビルドしたアプリは checkout の版のみで更新を判定し、backend の版が取得できないときは通知しない。手元でビルドしたアプリは、リリースビルドも含めて checkout のみを更新するため、アプリはビルドし直して起動する。Windows のアプリは backend を `.venv\Scripts\python.exe -m mashu` で起動する。
- アプリの設定で別の checkout を指定している場合、スクリプトは何も変更せずに、指定されている checkout を表示する。
- アプリからの更新は、導入済みのアプリのバージョンにかかわらず、`4.2.0-beta.1` のようなプレリリースを更新先に選択しない。プレリリースを導入できるのは `--pre`（Windows では `-Pre`）のみである。プレリリースを導入したアプリも、それより新しい正式版が公開されれば、アプリから更新できる。
- アプリからの更新は、各段階、`mashu admin migrate` の出力、失敗の理由を `update.log` に追記する。場所は、Mac では `~/Library/Application Support/dev.mashu.desktop/update.log`、Windows では `%APPDATA%\dev.mashu.desktop\update.log` である。Windows のインストーラはアプリの終了後に動作し、その成否は画面に表示されないため、アプリを入れ替えた次の起動時に、起動したバージョンを記録する。`update.log` に書き込めないときは、更新を開始しない。スクリプトによる更新は、進捗を端末に表示し、`update.log` には記録しない。

</details>

## 配信の仕組み

agent は自分が何を知らないかを知らないので、検索に任せた規則は必要なときに参照されない。そのため agent 向けの Memory の検索機能は設けず、`session_bootstrap` がセッションの開始時に、そのセッションに当てはまる Memory をまとめて配信する。

| 配信先 | 配信対象のセッション | 配信時点 | 向いている規則 |
|---|---|---|---|
| always | すべて | 開始時 | どの作業でも遵守する規則 |
| project | 選んだ Project のいずれかのフォルダで開いたセッション | 開始時 | 特定のプロジェクト、または複数のプロジェクトのみで必要な規則 |
| topic | topic の Project が一致するセッション。Project が無ければすべて | 開始時には見出しの一行のみを配信。本文は agent がその作業を開始するときに読む | 特定作業の間のみ必要な規則 |

project は「どこで」を絞り、topic は「何の作業のあいだか」を絞る。topic は本文を push しないが、見出しと発動条件は毎回配信されるため、agent は何があっていつ読むべきかを把握した状態で本文を読むことができる。

`session_bootstrap` は以下の順に返す。

1. always の Memory
2. 現在の Project の Memory
3. topic の見出し（名前、規則の数、発動条件）
4. active な Task の card（完全な Task ID、名前、goal、status、phase（指定時）、詳細の件数、最終確認日時）
5. 有効な Temporary Context
6. review を待つ candidate の件数

topic の本文と source、Task の approach、open questions、blockers、next actions の本文、Ledger、dormant と closed の Task は配信されない。agent は Task を続ける前に `task_get` で全文を読む。

### 容量

配信対象の規則をすべてセッション開始時に提示できるよう、Memory の容量には上限を設けている。上限を超える変更は保存せず、残りの容量と、容量を確保する方法を表示する。

~~~text
全体                 4000 token
Memory               2000 token（always は 800 まで。各 Project は always と合わせて 2000 まで）
Task cards            800 token / session（1 Task 200。入りきらない Task は名前だけを 200 まで）
Task detail           800 token / Task（常時は配信しない）
Topic body            800 token / topic（常時は配信しない）
Temporary Context     400 token
~~~

<details>
<summary>topic 見出し・Task card の計算と上限変更時の挙動</summary>

topic の見出しの行も Memory の容量に数える。Project を持たない topic の行は always に、Project を持つ topic の行はその Project に入る。Task card の合計の上限は配信時に適用する。最後の活動が新しい Task から順に card を載せ、入りきらない Task は短い ID、名前、最後の活動日だけを並べる。

上限と Memory 本文の字数（既定 120 字）は、デスクトップアプリの設定の「配信」にある「配信量の上限」か、TUI の Settings の Delivery limits で変更できる。値は DB の `setting` テーブルにある。書き込みの判定と `session_bootstrap` は呼ばれるたびにこの値を読むので、変更は保存した直後から有効となる。MCP server が agent に示す上限の数字だけは起動時に読むので、次に開くセッションから変更が反映される。上限を現在の使用量より下げても記録は消えないが、超えている間は量を増やす書き込みが拒否される。Task の card は古いものから配信されなくなる。タスクごとのユーザーの決定（ruling）の件数（既定 10）、決定 1 件の本文（既定 120 字）、決定 1 件の原文（既定 300 字）も同じ画面で変えられる。件数を下げても今ある決定は消えず、増やす書き込みだけが拒否される。

</details>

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

<details>
<summary>Project の削除と保管の条件</summary>

Project は `mashu project --remove <name>`、TUI の `x`、デスクトップアプリの削除で消せる。active な Memory、フォルダ、open な Task、未完了の topic、有効な Temporary Context、review を待つ candidate や変更の提案が残っている Project は、残っているものを示して拒否する。一度も使われていない Project は削除し、過去の記録が参照している Project は一覧から外して保管する。保管した Project の名前は再利用できない。

</details>

Task の card は、その Task の Project のセッションにだけ配信される。

## Topic

topic は、特定の作業をしているあいだだけ必要な規則のまとまりである。名前、発動条件の一文、Project を持ち、任意で action と原典（source）を持つ。セッションの開始時には `難易度較正 (9 rules): Before changing difficulty levers or win rates` のような見出しの一行だけが届き、agent はその作業に入るときに `memory_list(topic=...)` で本文を読む。

<details>
<summary>topic の作成、原典と action の設定、規則の登録例</summary>

~~~bash
mashu topic
mashu topic --add 難易度較正 --project enrai --trigger "Before changing difficulty levers or win rates"
mashu topic --edit 難易度較正 --source "Projects/Enrai/難易度.md#レバー"
mashu topic --edit 委譲 --action delegate
mashu topic show 難易度較正

mashu remember "Do not change ship stats to set difficulty" --topic 難易度較正
mashu deliver 1a2b3c4d topic --topic 難易度較正
~~~

有効な規則がない別の topic を削除する例。

~~~bash
mashu topic --remove 旧設定
~~~

</details>

プロジェクトのどの作業でも遵守する規則には project を選択し、そのプロジェクトの一部の作業でのみ必要なら topic を選ぶ。特定の操作の直前に必ず目に入れたいなら、その topic に action を結びつけ、[PreToolUse hook](setup.ja.md#pretooluse-hook-で特定操作の前に規則を示す) を利用する。一つの action に結びつく topic は一つだけで、action は topic の編集でだけ設定できる。

`--remove` で消せるのは active な規則を持たない topic だけである。一度も使われていない topic は削除され、retire した規則や提案が名前を参照している topic は、履歴を保つために archive されて一覧から消える。topic を作るのは User で、agent が作成できるのは、User の明示的な指示で規則を追加するか移すときのみである。

### topic の原典（source）

source は、topic の規則が要約している長い本文の場所である。Obsidian の vault のルートか、リポジトリのルートからの相対パスで書き、`#見出し` を添えてよい。絶対パス、`~` で始まるパス、`..` で外へ出るパスは拒否する。

ノートの本文は `knowledge_read` が読む。source と同じ相対パスを受け取り、`.md` は省いてよく、`#見出し` があればその節だけを返す。`knowledge_search` は、パスか本文に語を含むノートの相対パスを返す。読む先（ナレッジの置き場）は設定で一つ選ぶ。

| 置き場 | 選ぶ設定 | 読み方 |
|---|---|---|
| 手元の vault | `MASHU_VAULT_ROOT` | そのフォルダの中のファイルを読む |
| Google ドライブのフォルダ | `MASHU_DRIVE_FOLDER_ID` | サーバーに付いたサービスアカウントで、そのフォルダの下のみを読む。Cloud Run のように、メタデータサーバーから token を取得できる環境でのみ動作する |

<details>
<summary>パス解決と優先順位の詳細</summary>

vault の場所は環境変数 `MASHU_VAULT_ROOT` のみが持ち、DB には保存しない。`MASHU_VAULT_ROOT` が設定されていて、source の最初の要素が vault の直下にあれば、`memory_list(topic=...)` は source に加えて、絶対パス `source_path` と、そこにファイルがあるか `source_exists` を返す。bootstrap の見出しには source を載せない。

`MASHU_VAULT_ROOT` と `MASHU_DRIVE_FOLDER_ID` の両方が設定されていれば、ドライブを読む。ドライブに同期した vault は、vault のルートに当たるフォルダの ID を渡せば、手元と同じ source で読める。サービスアカウントが見えるのは User が共有したフォルダのみであるため、共有するフォルダが読める範囲を決める。いずれの置き場も読み取り専用で、書き換えない。

</details>

## Project と Task

複数の CLI で作業すると、作業の現況や方針の決定理由が git の履歴、リポジトリ内の文書、Obsidian、過去の会話等に分散する。次のセッションで作業を再開する際に必要な情報は、Task に記載する。

Task は Project に属する。Task は複数のセッションにまたがる作業のみに作成し、一つの依頼や、大きな作業の一工程のためには作成しない。

~~~bash
mashu project --add website --folder ~/work/website

mashu task list                   # --dormant、--closed で状態を変える
mashu task show 1a2b3c4d
mashu task create "Add CLI help" --project mashu --goal "Every command explains itself"
mashu task touch 1a2b3c4d
~~~

新しいリポジトリを Mashu に接続するには、デスクトップアプリの作業画面で Project を作成する。作成フォームでフォルダを選ぶと名前がフォルダ名で埋まり、作成すると、Project と、そのフォルダからその Project への対応が同じ transaction で登録される。フォルダは Project の画面で後から追加し、外せる。作成でも追加でも、そのフォルダがすでに別の Project または「無視するフォルダ」に属していれば、上書きせずに拒否するため、移すときは元の側から外してから加える。削除して保管された Project の Task は reopen できない。フォルダの欄は、どの画面でもシステムのフォルダ選択ダイアログで選べ、`~` から始まるパスを直接入力することもできる。

`mashu task create` と MCP の `task_create` は、`--project`（`project`）を省くと、現在のディレクトリが属する Project に Task を配置する。

Task の Current State は goal、approach、status、phase、open questions、blockers、next actions からなる。作業画面の「段階」（phase）は、着手前、作業中、検証中、ユーザー待ち、外部待ち、停止中から選択する。未指定でもよい。

Task が次のセッションへ渡すのは、この Current State と、User の裁定（ruling）と、artifact（外部成果物の場所）のみである。ruling は User がその作業について決定したことで、agent は User の言葉の原文を添えないと書けない。取り下げにも、その ruling についての User の言葉が必要である。試したことや見つけたこと、測定、退けた案はプロジェクトの文書に記載し、artifact で指す。agent が書いた過去の attempt と decision は消さずに残り、`mashu task show` や GUI で読めるが、agent には返らない。close のときの checkpoint は履歴として別に残る。

- open な Task は、活動が 14 日途切れると dormant になり、bootstrap から外れる。`mashu task touch` で活動期限を延長すると戻る。デスクトップアプリの「休止にする」は、活動期限をその場で切らせて dormant にする
- User は CLI、TUI、デスクトップアプリで Task を作成し、touch し、close し、reopen し、Current State を修正できる
- agent は MCP で Current State と履歴を記載する
