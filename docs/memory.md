# Mashu Memory 仕様

**Mashu は「覚えるべき情報」を推測するシステムではない。忘却による損害が観測された知識だけを常設化するシステムである。**
(Mashu is not a memory extraction system. It is an evidence-gated persistent instruction system.)

この一行が、外形の似た仕組みとの分かれ目である。経験・嗜好・手順を自動抽出して統合する系（Codex の native memory がその代表）は「将来役に立つか」を最適化する。Mashu は役に立つかを一切問わない。問うのは「忘れた結果として実害が観測されたか」だけであり、実害が観測されるまでは何も常設化しない。抽出も統合も、Agent の判断で知識になる経路も持たない。

本書は Memory subsystem の仕様である。作業状態を扱う Project State と、bootstrap・token budget の統合は `docs/project-state.md` に記す。

## 1. コンセプト

**覚えておくと便利そうな内容は全部捨てる。「忘れたら本当に困る」が実証されたものだけ残す。**

| | Memory の扱い |
|---|---|
| 入口 | 損害の実証 |
| 配信 | 存在の全量 push |
| 量の管理 | 入口で絶つ |
| Review | 例外処理（週に数件） |
| 未審査の知識 | 一切配信されない |

入口を「長期価値がありそうな情報」に置くと、価値の的中率が低い入口から大量に入り、下流のすべて、すなわち Review、重複検出、retire 対象の洗い出し、配信のトークン予算が、その量を捌くためだけに肥大する。検索（pull）は Agent が「知らないことを知らない」限り起動されず、総量が大きければ push は予算に収まらない。書く側の過剰と読む側の不達は、どちらも Active な Memory の総量が大きいという同じ原因から出る。だから入口で量を絶つ。

この原理には既に存在証明がある。ユーザーの常設指示ファイル（CLAUDE.md / AGENTS.md）は、繰り返された実害から生まれた規則だけを持ち、小さいから毎セッション確実に読まれ、実際に機能している。Memory は「常設指示の一行が実害から生まれる過程」を、複数 CLI が共有できる形で制度化するものである。

置き場の分担も明確になる。便利メモは Mashu の対象外であり、各プロジェクトのドキュメントか Obsidian が持つ。Memory が持つのは、忘れると損害が出ることが実証された規則と事実だけである。作業状態は Memory とは別の種類のデータ（Project State）として扱う（`docs/project-state.md` 2 節）。

## 2. 実証の定義

次の二つだけを実証と認める。

| 実証 | 定義 | 昇格候補になる条件 |
|---|---|---|
| **事故** | 知識の欠落・陳腐化が誤った作業を実際に生んだ | 1 回で候補になる |
| **明示** | User が記録を明示的に指示した | 即時（経路は 4.1 節） |

「あとで役立ちそう」はどちらにも該当しない。該当しないものは候補にすらならない。

この基準の値段は、初回の痛みを一度払うことである。事故は初回で候補になるので、払うのは一度で済む。

## 3. `ledger`（配信されない記録）

Memory の手前に、知識ではない記録を持つ。Review を要さず、他のセッションへ主張として配信されることはない。

append-only の記録で、1 エントリが一度の痛みに対応する。

| フィールド | 内容 |
|---|---|
| kind | `incident`（誤った作業が出た）/ `explicit`（User 明示の記録。4.1 節の即時経路が evidence として残す）/ `claimed`（Agent が運んだ User の記録指示。4.1 節の経路 2 が evidence として残す）/ `proposed`（Agent が自分の replace 提案のために書いた後継の本文。User の指示ではない）/ `friction`（報告は受けず、既存の行だけがある） |
| what | 何が起きたか |
| prevention | 何を知っていれば防げたか。**照合のキーになる本文** |
| project_id | 起きた Project |
| source | セッション参照 |
| violated_memory_id | 報告者が「届いていたのに守られなかった」と名指した active Memory（任意） |
| ignored_task_id | 報告者が「state にあったのに使わなかった」と名指した Task（任意。読んだかどうかは問わない） |
| ignored_decision_id | その Task の中で事態を扱っていた過去の decision（任意。ignored_task_id を伴う。CLI の `--ignored-decision` だけが渡す） |
| ignored_source | 報告者が「ここにあったのに使わなかった」と名指した指示ファイルや skill（任意。~ かリポジトリからのパス、または `skill <name>`） |
| created_at | 記録時刻 |

`ledger` は知識ではない。配信されず、他のセッションに主張として届くことはない。役割は二つあり、痛みを安く残すことと、後から来る痛みの照合対象になることである。

**照合は pg_trgm で行う。** 埋め込みモデルは使わない。`pain_report`（7.1 節）は登録時に prevention を、既存の `ledger` の行、retire された Memory の tombstone、active な Memory と照合して返す。

照合先には優先順があり、先に当たったものが答えになる。

0. **報告者が `violated_memory_id` で active Memory を名指した**場合は照合より先に、その Memory に対する配信失敗として扱う（2 と同じく候補を作らず、`delivery_failure_suspected` を記録する）。名指された Memory が存在しないか active でなければ、何も書かずに拒否する。retire された規則は配信されておらず、守られなかった規則にはなれないからである。event の detail の `found_by` は `reported` で、類似度で見つけた 2 の `similarity` と区別する。`prevention_kind='work'` でも記録し、work は通常どおり Task に積む
1. **retire された Memory**（tombstone）に閾値以上で当たった場合も、retire の理由・種別・後継または移動先を返す。withdrawn / legacy との衝突は候補に添え、通常の incident 条件による候補生成を止めない。理由を読まずに採用することは許さない（4.1 節）。relocated は警告として示すが候補を止めない。superseded に対応する後継が同じ内容で active なら、active Memory に当たった場合として配信を調べる
2. **active な Memory** に閾値以上で当たった場合も昇格候補を作らず、「この規則は既に配信されている。入口ではなく配信を疑え」と返す。これは 10 節の三度目の痛みそのものであり、実証基準が三度満たされたのではなく、**配信が失敗した**証拠である。同じ文を二つ目の Memory として配信の容量に載せても何も直らないので、候補は作らない。`ledger` の行は残り、`delivery_failure_suspected` として event_log に記録され、`mashu status` が直近 30 日の件数を出す。ただし類似度は日本語の言い換えをほとんど拾えない。規則と痛みの言い換えは 0.05〜0.1 程度にしかならず、閾値 0.45 に届かない。0 の経路はそのために置く
3. **pending の昇格候補** に閾値以上で当たった場合は、新しい候補を作らず**今回の `ledger` の行を既存候補の evidence に追加する**（4.1 節）
4. `incident` は単独で昇格候補を生成する

報告者が `ignored_task_id` で Task を、または `ignored_source` で指示ファイルや skill を名指した場合は、照合 2 で配信失敗が見つからなければ 3 と 4 に進まず、候補を作らない。知識はその場所にあったので、欠けていたのは知識ではない。ここで「そこを読んでから動く」という規則を候補にしても、失敗したことを繰り返し求めるだけで、その review は User に回る。`ledger` の行は残り、`knowledge_unused` を event_log に記録し、`mashu status` が直近 30 日の件数を出す。この件数は Memory の入口ではなく、その場所の引き渡し方を疑う材料になる（`docs/project-state.md` 15 節）。その場所の文面や届き方を直すなら、それは `prevention_kind='work'` として Task に積む。名指されたものが候補を作らない以上、`prevention` に本文の上限は掛けない。名指された Task が無いか、decision がその Task のものでなければ、何も書かずに拒否する

`violated_memory_id` と `ignored_task_id` は、完全な id のほかに、SessionStart フックが出す 8 文字の前置きでも受ける。フックで配信されたセッションは完全な id を持たないからである

閾値は実測で較正する。機械判定を確定に使わず、類似候補を提示して人または報告した Agent に「同じ穴か」を確認させる。

## 4. 記憶（memory）

実証つきで昇格したものだけが入る。

| フィールド | 内容 |
|---|---|
| content | push される全文。規則だけを一文で書き、新しく書く本文は 1 件 `content_limit`（既定 120 字）まで |
| project_id | 所属 Project。無指定は全域を意味する（delivery = `always` の規則と、Project を持たない topic の規則がこれに当たる）。`always` の規則は所属 Project を持たず、DB の CHECK が拒む。候補の Project や、配信を変える前の Project は、`always` で書くときに落とす。CLI で `always` に `--project` を添えると拒否する。delivery = `project` の規則は、`memory_project` に挙げたほかの Project にも届く |
| delivery | `always` / `project` / `topic:<name>` |
| evidence | 根拠となる `ledger` の行への参照（1 件以上、必須）。参照先が実在する `ledger` の行であることは DB のトリガが検証する。`ledger` は append-only なので、書き込み時に実在した参照は失われない |
| status | `active` / `retired` |
| retirement_kind / retire_reason | retire したときだけ持つ。理由は必須。kind は `withdrawn` / `superseded` / `relocated` / `legacy` |
| superseded_by | `superseded` の後継 Memory ID |
| relocated_to_kind / relocated_to_id | `relocated` の移動先 |

- 汎用の Entity / Version / Proposal の表は持たない。本文の revision 表と、既存 Memory の retire / replace / restore / redeliver だけを扱う `memory_change` を使う
- **evidence の無い active な記憶は存在できない**（User 明示の場合は明示の記録そのものが evidence になる）
- content の改訂は User のみが行い、revision に旧本文が残る
- **content には 1 件ごとに 120 字（`char_length`。既定値で、設定画面の `content_limit` で変えられる）の上限を置く。**規則の理由・測定値・日付・経緯は `why`（500 字まで）に書き、evidence の `ledger` の行の `what` として残す。`why` を渡さなければ `what` は定型文になる。理由はあとからデスクトップアプリの「編集」から足したり、最新の理由を元に書き直したりできる。どちらも、`mashu remember` が書くのと同じ kind = `explicit` の行（`prevention` はその時点の本文）として evidence に加わり、前の理由も残る。理由だけを変えたときは本文・配信・`updated_at` は変わらない。`ledger` の行は追記しかできないので、書き忘れた理由を残す道はこれだけである。`ledger` の行は `memory_get` で読めるが push されない。容量（4.2 節）が縛るのは Active な Memory の総量で、1 件の長さではない。本文に理由や測定値が混ざると、規則そのものが読み取りにくくなる。上限を掛けるのは呼び出し側が新しく書く本文だけで、`mashu remember` / TUI の登録、`memory_admit` と `memory_nominate` の本文、候補と Memory の本文の編集、採用時の書き換え、`pain_report` の `rule` の `prevention`（候補の本文になる）が当たる。Temporary Context からの変換も、新しい Memory の本文を作るので当たる。書き換えずに引き継ぐ本文、つまり本文を変えない候補の採用、復帰、配信の変更、retire には掛けない。上限より前に書かれた本文を、ほかの操作のたびに書き直させないためである。超えた書き込みはフィールド名・上限・実際の長さを添えて拒否し、残りの置き場所（MCP では `why`、CLI では `--why`、`pain_report` では `what`）を文面で示す。空白しか含まない本文は、push すると空行になるだけなので、同じ経路で拒否し、DB の CHECK でも止める
- 個人識別情報（本名、所属、学籍番号、ホームディレクトリを含む絶対パス）を含む書き込みは入口で拒否する。パターン一覧はリポジトリ外の既存ファイル（commit hook と共用）を読む。一覧が見つからない、または読めないときは「合格」ではなく「検査できなかった」と報告して書き込みを通す
- 例外として、参照を持つフィールド（`conversation_ref`、evidence の `ref`、artifact の `locator`）だけはホームディレクトリを `~` に書き換えてから検査する。これらのフィールドに入るホームのパスは禁止パターンによる拒否の大半を占め、参照は誰かが選んだ本文ではないので、書き換えても provenance は崩れない。本文のフィールドは書き換えずに拒否する
- 拒否には、当たった引数の名前（リストの項目なら `artifacts[0].locator` のように位置まで）と、その本文の中の文字位置とパターンの番号を添える。どこを直せばよいかが分からない拒否は、Agent に関係のない引数を書き直させるだけだからである。当たった文字列とパターンそのものは拒否理由にもログにも載せない。一覧は非公開で、拒否は記録に残るからである

### 4.1 昇格（admission）

候補（nomination）を作れるのは二経路である。

1. `pain_report` の incident（自動生成）
2. Agent が会話中の User の記録指示を運ぶ場合（`memory_admit` に本文と指示の短い原文を渡す。指示は kind = `claimed` の `ledger` の行として残り、それが evidence になる。`why` を添えると、その行の `what` に理由が残る。この先は次に述べる「エージェントの承認」で分かれる）

**Agent が引いた User の原文だけで規則を足したり差し替えたりしてよいかは、User が「エージェントの承認」（`setting` の `agent_approval`）で決める。既定はオフである。**切り替えはデスクトップアプリの設定、TUI の Settings、`mashu approval on|off` で行う。Agent も CLI を実行できるので、`mashu approval on` は標準入出力が端末であり、確認に `on` と打たれたときだけオンにする。オフにする向きは確認しない。サーバーは、会話中に本当にその指示があったかも、User がその場の注意でなく続く規則として残すつもりだったかも検証できない。Agent が User のその場の訂正を恒久規則と取り違えることもあり、MCP instructions の文面ではそれを止められない。どのモデルなら任せてよいかは Mashu ではなく User が判断するので、境界をスイッチとしてコードに置く。

- オフのとき、`memory_admit` は候補を作るだけで採用しない。`ledger` の行の `what` には、理由の下に Agent が引いた原文と会話参照を入れ、review で読めるようにする。本文が既存の pending 候補と照合で一致すれば、その候補の evidence に足す。応答は候補が待ち行列にあることを告げ、User に「記憶した」と報告しないよう文面で指示する。delivery と topic は User が review で選ぶので、Agent が渡しても読まない。候補 ID を渡す採用は拒否する。`memory_change_instructed` の replace は提案を作るだけで適用せず、`memory_change_apply` も replace の提案を適用しない。
- オンのとき、`memory_admit` は候補の作成と採用を同じ transaction で行い、1 回の呼び出しで完了する。replace も提案から適用まで 1 回で行う。

どちらの場合も、retire・復帰・配信の変更は明示指示を受けた Agent がその場で実行する。Agent の実行には別画面での再承認を要求しない。 出所には `user_instruction` と指示の短い原文、会話参照を記録し、actor は Agent として残す。MCP の Tool は承認の種類を引数に取らず、サーバーが `user_instruction` を記録する。Agent が実行できる承認はそれしか無いので、引数にしても誤りの元にしかならない。これは認証ではなく監査用の出所記録であり、サーバーは会話中に本当にその指示があったか検証できない。Agent 自身の有用性判断、confidence、反対が無かったことは承認ではない。MCP instructions と運用上の信頼でこの境界を守る。

Agent による新規採用は、エージェントの承認がオンのときだけ、明示指示の根拠を伴う `memory_admit` を通る。`memory_nominate` は候補を作るだけで採用せず、Agent が自分で出す replace 提案の後継候補を作るときに使う。その本文は User の指示ではないので、kind = `proposed` の `ledger` の行と候補として記録し、似た pending 候補にも合流しない（合流すると提案が固定した本文と違うものが返る）。MCP 側に会話の真正性を検証する仕組みはない。**Agent が独自に判断した採用・retire・置換・復帰は提案にとどめ、明示指示かサーバーに実装済みの条件が無ければ適用しない。**直接 CLI / TUI 操作は `user_direct` として Agent の実行とは区別する。

エージェントの承認がオンのとき、本文を渡された `memory_admit` は、Agent がまだ読んでいないものがあれば採用せずに止まる。一つは候補が照合によって既存の pending 候補に合流した場合で、Agent はその候補の本文と evidence を見ていない。もう一つは候補が withdrawn / legacy の conflict を持ち、その conflict ID と conflict に触れた指示が承認根拠に無い場合である。止まったときは作った `ledger` の行と候補だけを確定し、候補の `version` と conflict を返す。Agent はそれを読み、`nomination_id` と読み取った version を渡して `memory_admit` を呼び直す。この経路では本文・project・kind・evidence・conflict が読み取り後に変わっていれば適用を拒否する。admission の request ID には初回応答全体を保存し、後から Memory が編集・retire されても再送には同じ応答を返す。止まった応答も request ID とともに記録し、同じ request ID の再送には最初の停止応答を返して、`ledger` の行と候補の evidence を増やさない。

エージェントの承認がオンのとき、`memory_admit` で `delivery='topic'` にまだ無い topic を指定するときは、発動条件の一文（`topic_trigger`）と、見出しを載せる Project（省略すると全セッション）を添える。topic は記憶の採用に進む直前に同じ transaction で作り、採用せずに止まった場合も、容量の判定などで拒否された場合も作らない。空の topic を残さないためである。作成の event には採用と同じ承認出所を記録する。発動条件が無いときは、何を渡せばよいかを示して拒否する。既にある topic に発動条件を渡せるのは、その topic と同じ発動条件・Project のとき（同じ request の再送）だけである。新しい topic の原典（5 節の source）は `topic_source` で添えられ、既にある topic に渡せるのは同じ source のときだけである。

直接操作と review では User が delivery を選ぶ。エージェントの承認がオンで Agent が採用する場合は、nomination の Project と既定 delivery を使い、必要な指定は提案に含める。

**重複の防止は照合が担い、lock は同時到着だけを担う。**候補の生成前に pending の候補と照合し、閾値以上なら新規候補を作らず今回の `ledger` の行を既存候補の evidence に追加する。同じ規則が待ち行列に二行並ぶと、人は二度決めても配信の容量には一つしか載せられず、しかも重複は読むまで見えない。ただし二度目・三度目の痛みを捨ててよいわけではない。**何回起きたかは、配信の容量に載せるかどうかの判断のほとんどを占める。**保留中（`deferred_at`）の候補に evidence が付いた場合は保留を解いて一覧へ戻す。保留は「今は決めない」という当時の状況についての判断であり、その後さらに痛んだなら状況が変わっている。保留の理由（`defer_reason`）は残し、次の読み手が自分の以前の言葉を新しい痛みの隣で読めるようにする。

**retire された Memory との衝突は、admission のすべての経路で確認する。**withdrawn / legacy は conflict として理由を提示し、その判断を踏まえて採用する指示を記録する。経路ごとの扱いは次のとおり。

| 経路 | 扱い |
|---|---|
| `pain_report`（1） | 通常の条件で候補を生成し、衝突した tombstone の id を `conflicts` に記録する。active な後継と一致すれば配信問題として扱う |
| `memory_admit` に本文を渡す経路（2） | 候補に衝突した tombstone を記録し、review に表示する。エージェントの承認がオンなら、withdrawn / legacy はその conflict を踏まえた明示指示なしに採用できず、採用せずに候補を返す。relocated / superseded は警告として応答に含める |
| `memory_admit` / `memory_change_apply` | nomination または proposal の version、対象、後継内容・Project・evidence、conflict の現在状態を照合し、読み取り後に変わっていたら拒否する。適用承認根拠を event に保存する |
| CLI / TUI の直接操作（登録、本文の書き換え、Temporary Context からの変換） | 直接操作として `user_direct` を保存する。withdrawn / legacy の conflict は理由を見せ、対象 ID の明示的な確認を要求する |

衝突を候補に積んで運ぶことで、新しい反証は候補一覧から消えない。一方で withdrawn / legacy は理由を確認して、それを踏まえて採用する明示指示がなければ適用されない。

### 4.2 容量（配信予算を、溢れた分を逃がす上限ではなく固定の容量として使う）

bootstrap で push される Memory の合計に硬い上限（既定 2000 token、`memory_capacity`）を置く。上限に達した状態での昇格は、既存の記憶の retire か project / topic への格下げとセットでない限り拒否される。

Agent 用の検索は無いので、溢れた分を逃がす先は無い。**容量は「全量 push が成立する大きさに Active な Memory の総量を保つ」ことそのものを強制する**。容量があるから push が成立し、push が成立するから「読むべきタイミングで読まない」問題が消える。

押し込まれるものが容量の外に居られないのは、期限つきであっても同じである。期限で消えるからといって、押し込まれている間だけ重さを免れる理由にはならない。

この 2000 token が数えるのは memory だけである。Temporary Context は専用の予算（400 token）を持つ（`docs/project-state.md` 8 節）。subsystem が互いの予算を暗黙に借りないためである（2 週間分の期限つき条件が、実証を経た規則の昇格を拒否できてはいけない）。それぞれが自分の入口で拒否され、押し込まれる総量（4000 token）は Mashu が一元管理する。

**delivery が `always` の規則には、全体の容量の内側にもう一段低い上限（既定 800 token、`always_capacity`）を置く。**always の 1 token は、どの project も使えない 1 token である。共有の上限だけを持たせると、`always` の規則は決して溢れない。溢れる代わりに、project が必要とするはずの余地を、大半のセッションには要らなかった規則で静かに使い切る。project の側は何一つ拒否されないまま予算だけが無くなるので、どこにも失敗が現れない。

**複数の Project に届く project の規則は、届く Project のそれぞれの容量に数える。**本文の改訂、復帰、届く Project を増やす配信の変更は、届くすべての Project のセッションで判定する。

**行数で数える代理指標は使わない。**規則の長さは一定でないので、件数は予算の代理にならない。

`always` への追加で拒否されたものには、project 規則には無い出口が一つある。一箇所でしか効かない規則なら、どこで効くかを言えばよい（`mashu deliver <id> project --project <name>`）。

拒否の文面は、書き込み前の空きを示す。always への追加が拒否されたときは、代わりに topic へ置いた場合に `always` の容量から使われる量も添える。Project を持たない既存 topic ごとの見出しの増分（規則を持つ topic なら規則数の表記が変わる分だけ、空の topic なら行全体）と、新しい topic なら見出し一行ぶんの見積もり方である。topic への追加が見出しの行で拒否されたときは、その行の全文と token 数を示す。空の topic は見出しを出さないので、最初の規則で行全体が容量に載るからである。出口は書き込んだ経路の言葉で示す。CLI からは `mashu` のコマンド、MCP からは `memory_change_propose`（retire）や `memory_redeliver` の tool 名である。

**topic（5 節）の見出しの行も、push される量として数える。**Project を持たない topic の行は全セッションに届くので `always` の容量に、Project を持つ topic の行はその Project に数える。行を数えるのは、その topic に active な規則が 1 件以上あるあいだだけである。topic の本文は bootstrap に載らないので容量を使わない。ただし読んだときに一度に届く量なので、topic ごとに上限（既定 800 token、`topic_capacity`）を置く。特定の作業でしか効かない規則は、project でも always でも topic へ移すことで容量を空けられる（`mashu deliver <id> topic --topic <name>`）。

### 4.3 retire

- retire の理由は必須で、理由の再入力は要求しない。状態は `active` / `retired` のまま保ち、どの経路で retire されたかを `retirement_kind` に記録する。

| retirement_kind | 記録する経路 | 類似内容の再登場時 |
|---|---|---|
| `withdrawn` | 人が理由を添えて retire した（誤りだった、前提や適用条件が終わった） | 理由を conflict として示し、採用にはそれを踏まえた明示指示が要る |
| `superseded` | replace が後継 Memory を採用した | 後継 ID を示し、重複・矛盾を確認する |
| `relocated` | Temporary Context への変換、またはその移動を指す提案 | 移動先の種類と ID を示し、再候補化は妨げない |
| `legacy` | 旧データで分類されていない | 旧理由を conflict として示す。自由文から自動分類しない |

- 人は種別を選ばない。「誤りだった」と「もう要らない」を分けると、似た規則が戻ってきたときに止めるかどうかを retire のたびに選ばせることになり、どちらを選ぶべきか判断しにくい。人が retire した規則は、エージェントが黙って書き戻せないよう、どちらも理由を見せて確認を求める側にそろえる。superseded と relocated は、後継や移動先へのリンクを運ぶために残し、それを作る操作だけが記録する。

- `superseded` は後継 Memory ID を、`relocated` は移動先の種類と ID を保存する。自己参照、循環、存在しない参照は拒否する。
- bootstrap と類似照合結果は retire された Memory の本文を返さない。明示的な `memory_get` と管理画面では、本文・revision・evidence と retired 状態・理由・後継または移動先をまとめて返す。
- 復帰は通常の本文・容量・重複・conflict 検査を通す。withdrawn / legacy の復帰には、retire の判断を覆す明示指示と理由を記録し、過去の retire の event は残す。User は `mashu restore`、TUI の retired 一覧の `o`、デスクトップアプリの「復元」から直接復帰できる。そのとき入力した理由が覆す理由で、承認の出所は `user_direct` として restore の event に残る。
- `replace` は一つの transaction で後継の採用と旧 Memory の retire を行う。容量は完了後の active 集合に対して判定し、失敗時は元の active 集合を保つ。
- Temporary Context への変換は `relocated` と移動先を記録する。逆変換はその移動済み行だけを扱い、無関係な withdrawn / legacy の理由を一括上書きしない。本文がそれらに当たるときは、ほかの直接操作と同じく理由を見せて対象 ID の確認を求める。
- CLI、TUI、デスクトップアプリの retire は理由だけを取り、`withdrawn` を記録する。`legacy` は既存データのためのもので、新しい retire には使わない。
- Agent による提案の詳細には対象本文・種別・入力済み理由・根拠・後継・conflict を並べる。User の適用キー自体が `user_direct` の承認であり、同じ確認は重ねない。
- 点検期日と、期限切れの項目の一覧は持たない。Active な Memory の総量が容量内なら、User は bootstrap の内容を日常的に目にしており、事実と合わなくなった行に気づいて点検するのは人自身である。この前提が破れた（Active な Memory の総量が目視で追えない規模になった）なら、それは容量の設定が誤っている

## 5. 配信

Agent に知識を届ける経路は、すべて存在の push から始まる。Agent 用の検索は無い。人が CLI / TUI で Memory 全体を調べる操作は配送ではない。配信には三つの経路があり、受け持つ失敗が異なる。topic は action を持つと、行為の直前にも規則を突きつける（5.2 節）。

| delivery | 誰に届くか | いつ届くか | 受け持つ失敗 | 例 |
|---|---|---|---|---|
| `always` | 全セッション | 開始時（bootstrap） | どの作業でも破ると損害が出る規律の不達 | 検証の証拠なしに完了と言わない |
| `project` | 選んだ Project のどれかに route が当たるセッション | 開始時（bootstrap） | 無関係な領域の規則が `always` の規則を希釈する | 特定の計算機環境の接続規律、特定ソフトの落とし穴 |
| `topic:<name>` | 見出しは topic の Project が当たるセッション（Project が無ければ全セッション）、本文はその作業に入ったセッション | 見出しは開始時（bootstrap）、本文は作業に入るとき（`memory_list(topic=...)`） | 一部の作業でしか要らない規則が、その作業をしない大半のセッションで配信の容量を使う | 特定プロジェクトの難易度較正の規律、音声処理の落とし穴 |

軸は二つある。**project は「どこで」を絞り、topic は「何の作業のあいだか」を絞る。**「いつ」は topic の action が受け持つ。

- always と project の違いは配達先の絞り込みである。目的は `always` の規則を最小に保つことである。押し込む量が増えるほど一行あたりの遵守は薄まるので、領域固有の規則を全セッションに送ることは、その規則のためでなく `always` の規則全体の効力のために有害である
- bootstrap と guard の違いは提示の時機である。開始時に読んだ規則が、数十ターン後の判断の瞬間には効いていないことがある。action を持つ topic は、その規則を判断の直前に、呼び出しの文脈へ足す形で示す
- project と topic の違いは、規則が効く条件の種類である。project の条件は cwd で決まる場所だが、同じ場所でも作業の種類によって要る規則は変わる。project に置かれがちな規則の多くは、特定の作業をしているときだけ効く。それを project に置くと、その作業をしないセッションにも毎回本文を押し込むことになる。topic は名前・規則数・発動条件の一行だけを push し、本文は条件に当たる作業に入るときに Agent が読む

**project の規則は複数の Project に届けられる。**常時は要らないが、いくつかのリポジトリで効く規則は、一件のまま届く Project を選ぶ。Project ごとに複製すると、同じ文が配信の容量を Project の数だけ使い、改訂も retire も一件ずつになる。規則は所属 Project（`memory.project_id`）を一つ持ち、それ以外の届け先を `memory_project` に持つ。候補・提案・`ledger` の行は所属 Project だけを運ぶ。届く Project を選ぶのは User の直接操作（`mashu deliver` と `mashu remember` の `--project` の繰り返し、TUI、デスクトップアプリ）である。所属 Project を外すと、残りの最初の Project が所属 Project になる。配信先を always か topic へ移すか、所属 Project を別の Project へ移すと、それ以外の届け先は DB のトリガが外す。所属 Project を保つ本文の改訂・replace の後継・復帰は、それ以外の届け先も保つ。`memory_list(project=...)` は、その Project に届く記憶を返す。

guard は topic の Project に従う。action を持つ topic が Project を持つ場合、発火はその Project のセッションに限られる。

topic は本文を pull で届ける。検索による pull が起動されないのは、Agent が自分の知らないことを知らないからである。topic は見出しと発動条件を毎回 push するので、Agent は何があり、いつ読むべきかを知っている。これは Task card が採る二段構造、つまり存在は push し、詳細は既知の名前から決定的に pull する形（`docs/project-state.md` 8 節）と同じである。残る失敗は、Agent がいまの作業を発動条件に結びつけ損ねることであり、10 節の観測で数える。

**topic は原典の場所（`source`）を持てる。**役割を分けると、長い人間の文章は Obsidian の vault が持ち、Mashu は短い規則を push し、行為の前に topic の規則を示し、書き込みを hook の検査で止め、Task を引き継ぎ、外部の原典を指す制御の役割を受け持つ。ところが「X を論じる前に元の Obsidian ノートを開け」という規則は、そのノートがどこにあるかを言わない。source は vault のルートかリポジトリのルートからの相対パスで、`#見出し` を添えてよい。絶対パス・`~` で始まるパス・`..` で外へ出るパスは拒否し、本文と同じく禁止パターンの検査を通す。vault の絶対パスは利用者を特定できる名前を含むので DB には保存せず、環境変数 `MASHU_VAULT_ROOT` だけが持つ。設定されていて source の最初の要素が vault の直下にあれば、source を vault のノートとみなし、`memory_list(topic=...)` は `#` 以降を除いた絶対パス（`source_path`）とそこにファイルがあるか（`source_exists`）を返す。確かめるのは stat だけで、ノートの中身は読まない。中身は agent が `knowledge_read` で求めたときだけ、設定したナレッジの置き場（手元の vault か、`MASHU_DRIVE_FOLDER_ID` のドライブのフォルダ）から読み、DB には写さない。最初の要素で判定するのは、リポジトリ相対の source を vault の中の存在しないノートと取り違えないためである。action を持つ topic が規則を示すときは、規則の後に source の一行を添える（5.2 節）。bootstrap の見出しには source を載せない。見出しは毎回 push される量であり、原典が要るのはその作業に入るときだけだからである。

### 5.1 session_bootstrap

セッション開始時に一度呼ぶ。**呼び出し規律の置き場所は MCP server の instructions である。**規律（開始時に一度 bootstrap、痛んだら pain_report、User の記録指示は memory_admit）はそこが運ぶ。Claude Code は instructions を 2 KB で切り詰めるので、instructions には使用頻度の高い規律から順に並べ、各 tool に渡す引数の細則（version、承認根拠、`successor_settings` など）はその tool の description に置く。2 KB の上限はテストで強制する。

**ただし `session_bootstrap` だけは、instructions に預けきらない。**MCP の仕様が規定するのは instructions の *配送* であって、client がそれをモデルに *提示する* ことではない。Claude Code は使うと文書化されているが 2 KB で truncate し、Codex には instructions が agent guidance として安定に機能しないという未解決の問題がある。

`pain_report` が呼ばれなかった場合の被害は、検出率が落ちることだけで、誤った情報は生まれない。`session_bootstrap` が呼ばれなかった場合の被害は違う。**active な知識そのものが届かず、しかもセッションは届いていないことに気づけない**（探しに行くための検索は無い）。全量 push が防ぐはずの不達が、push の見ていない扉から入ってくることになる。同じ扱いにしてよい失敗ではない。

そこで配送は二段にする。

1. **フックのあるクライアントでは、harness が配る**。SessionStart フック（`startup` / `resume` / `compact`）が `mashu bootstrap` の出力をそのまま文脈へ入れる。モデルが指示を読んで従うかどうかに依存しない。`compact` を含むのは、圧縮が同じ失敗の第二の扉だからである（session_id は変わらず、契約上 bootstrap は一度しか呼ばれず、push が書いた文脈のほうが落ちる）。圧縮で落ちるのは push だけではなく、作業の途中で読んだ topic の規則も落ちる。そこで `compact` のときは、圧縮の前にそのセッションが `memory_list` で読んだ topic と guard が示した topic の名前を transcript から集め、`mashu bootstrap --topic` に渡して、その規則を開始時の内容の後に添える。添えるのはそのセッションが使った topic だけなので、使わないセッションの文脈は増えない。名前は tool の呼び出しと hook の添付からだけ拾い、会話や要約が同じ文言を引いていても数えない。`--topic` つきの bootstrap が失敗したときは、topic を外して開始時の内容だけを配る
2. **フックの無いクライアント（Codex CLI）向けに、指示ファイルへ 2 行の shim を置く**。「Mashu MCP が接続されていればセッション開始時に一度 `session_bootstrap` を呼ぶ。SessionStart フックが既に配信していれば不要」。指示ファイルを痩せさせる方針との衝突は、2 行という量で受け止める

フックが失敗したときは何も出力せず終了する。したがって「出たら呼ばない、出なければ呼ぶ」が自然に成立し、二重配信も無配信も起きない。同じ理由で、bootstrap はコードより古い store でも失敗してはならない。未適用の migration が足す表や列は読まずに残りを配り、未適用であることを返す。表と列が Project の名前に変わる 0025 より前の store では、何も配らずに未適用の migration だけを返す。`memory_project` がまだ無い store では、所属 Project だけで配る。topic の表がまだ無い store では、topic の見出しを空にして返す。topic の action 列がまだ無い store では、見出しはそのまま返し、guard は何も返さない。指示ファイル側に書くのはこの 2 行だけで、pain / nominate の規律は引き続き server の instructions が運ぶ。

返すもの。

- delivery = `always` の記憶（全文）
- 現在 Project に届く記憶（全文）。所属 Project がほかでも、届け先に現在 Project を含む記憶はここに入る。Project は route（cwd 対応表）か引数で決まる
- このセッションに見える topic の見出し（名前・規則数・発動条件）。Project を持たない topic と現在 Project の topic が見え、active な規則を持たない topic は載らない。本文は載らない
- active な Task の card（`docs/project-state.md` 8 節。各行に最終確認日時が本文として付く。dormant / closed は載らない）
- 有効な Temporary Context
- pending の候補件数（1 件でもあれば一行で知らせる）
- compaction の後だけ、圧縮の前にそのセッションが読んだか guard に示された topic の規則（全文。名前、action、source を添える）。見えない Project の topic、archive された topic、active な規則の無い topic は飛ばす

これで全部である。

### 5.2 guard（topic の action）

guard は action を持つ topic である。独立した delivery にはしない。一つの種類の作業に規則を絞るという点で topic と同じことをするので、別の仕組みにすると、見出しも一覧も持たないぶん読みにくい第二の方法になるからである。

- topic は action を一つ持てる（例 `delegate`）。PreToolUse フックが tool call を action に対応づけ（Agent / Task / SendMessage は組み込みで `delegate`、それ以外はインストールごとの設定）、`mashu guard <action>` でその action に結びついた topic の active な規則を読み、呼び出しの `additionalContext` として足す。呼び出しは止めない。委譲のたびに止まる手間が、規則で防げる損より大きいからである。文面は topic の名前を示し、topic に source（5 節）があれば規則の後に `Source: ...` の一行を添える。フックは `mashu guard --json` の各行の本文を一行ずつ並べるので、source は memory を持たない最後の行として返す
- 一つの action に結びつく open な topic は一つだけで、DB の部分 unique index が保証する。デスクトップアプリでは topic の作成・編集のどちらでも設定できる
- action を持つ topic も、見出しは他の topic と同じく bootstrap に載る。作業に入るときに読まれる経路はそのまま残り、guard はその上に重なる
- 発火は 1 セッションにつき行為ごとに一度（compaction のたびに改めて一度）。ただし、直前の compaction の再配信（5.1 節）がその action の topic の規則を既に運んでいれば、その世代では発火しない。同じ規則を二度見せないためである。発火は topic の ID とともに event_log に残る
- `guard_followed` の event は、呼び出しを止めていた hook が書いた既存の行だけがある。拒否の次の最初の呼び出しが同じ tool_input だったか、変えたかの記録で、`mashu status` の変わった割合はそこから出る
- Mashu の DB に届かないときは通す。接続できないことは、いま下そうとしている判断についての証拠ではない

bootstrap は「セッションの前提」を、guard は「判断の直前」を受け持つ。文脈にあることと、判断の前にあることは違う。

## 6. Temporary Context

期限つきの条件（今週のメンテナンス、明日リセットされる quota）は、書いた時点で失効時刻が分かっており、Review も retire も要らず、期限で勝手に消える。window の上限は 14 日。それより長い主張は期限つきの顔をした恒久の主張なので、通常の実証経路へ回す。

Temporary Context は User だけが CLI / TUI / デスクトップアプリから作る。Agent が書く経路は無い。project 規則と同じく、全セッション（`project_id IS NULL`）または複数の Project（`temporary_context.project_id` と `temporary_context_project`）へ届けられ、それぞれの Project の Temporary 容量に数える。期限の変更は変更時点から 14 日以内の範囲で行える。開始時点で expiry を指定した条件は、期限到来時に追加承認なしで配信対象から外れる。Memory 専用の expiry や汎用条件 engine は作らない。

Memories TUI の `c` とデスクトップアプリは、active な Memory と Temporary Context を相互変換する。Memory からの変換では期限を必須とし、元の Memory を `relocated` として移動先 ID とともに記録してから、本文と Project（複数 Project を含む）を保った Temporary Context を作る。デスクトップアプリでは変換先 Project や本文を選び直せ、topic Memory も配信先を指定して変換できる。逆変換では Temporary Context をその時点で終了し、指定した本文の active Memory を作る（デスクトップアプリでは配信先・topic・理由も選べる）。無関係な withdrawn / legacy conflict は上書きせず、容量の判定が拒否した場合は元の行を有効なまま残す。TUI の無指定変換では、topic は発動条件を移せないため対象外とする。

同じ画面の `r` は、選んだ Temporary Context を確認のうえその時点で終了する。誤って登録した条件を、期限まで配信させ続けないためである。行は削除せず、期限到来と同じく `expires_at` を現在時刻にして配信対象から外し、`temporary_ended` の event を残す。

## 7. インターフェース

### 7.1 Memory 関連 MCP Tool

| Tool | 役割 |
|---|---|
| `session_bootstrap` | 5.1 節の内容を返す。セッション開始時に一度 |
| `pain_report` | incident を `ledger` へ記録し、類似の `ledger` の行・tombstone・active な記憶を返す。候補を生成する。`rule` の `prevention` は候補の本文になるので本文の上限（既定 120 字）までとし、理由や経緯は `what` に書く。incident は誤った作業が実際に出たことに限る。届いていた規則が守られなかったときは `violated_memory_id` でその active Memory を指す（3 節の照合 0）。Task の state や ruling にあったときは `ignored_task_id`、指示ファイルや skill にあったときは `ignored_source` で指し、候補を作らない |
| `memory_list` | 指定 Project に届く active な記憶を列挙する。`always`（または `global`）は全セッションへ push される記憶を返す。`topic` を渡すと、その topic の発動条件・source（vault のノートなら `source_path` と `source_exists`）と規則の本文を返し、読んだことをセッション単位で event_log に残す |
| `memory_get` | 指定した Memory の本文、revision、evidence、retire の情報を返す。retire された Memory の本文は明示取得でのみ読む |
| `memory_nominate` | Agent 自身の replace 提案の後継を pending 候補として作るだけで採用しない。kind = `proposed` で記録し、他の候補に合流しない。本文は上限（既定 120 字）までで、理由は `why` に渡す |
| `memory_admit` | エージェントの承認がオフなら、指示の原文つきの候補を作るだけで採用しない。オンなら承認根拠を必須にして採用する。本文を渡すと候補の作成と採用を 1 回で行い（本文は 120 字まで、理由は `why`）、合流した既存候補や未対応の withdrawn / legacy conflict があれば採用せず候補を返す。候補 ID で採用するときは読み取った nomination version を必須にする。まだ無い topic は発動条件つき（原典を指すなら `topic_source` も）で指定すると記憶とともに作る。実行者 Agent と `user_instruction` の出所を別に保存し、request replay には初回応答を返す |
| `memory_change_propose` | Agent 自身の retire / replace / restore / redeliver 案を作成・更新する。redeliver は本文を変えずに配信条件だけを変え、まだ無い topic を名前と発動条件つきで指定すると適用時にその topic を作る。replace は後継 nomination version と配信条件を固定する |
| `memory_change_apply` | proposal version、対象 revision、conflict、承認根拠、request ID を照合して一度だけ適用する。エージェントの承認がオフなら replace の提案は適用しない |
| `memory_redeliver` | User が指示した配信条件の変更を、redeliver 案の作成と適用まで一つの transaction で行う。Project は一つだけ取り、所属 Project が変わらなければほかの届け先を保つ。指示の引用と会話参照を evidence にし、request replay には初回応答を返す |
| `memory_change_instructed` | User が指示した retire / replace / restore を、案の作成と適用まで一つの transaction で行う。replace の後継候補もその場で作る。エージェントの承認がオフなら replace は案の作成で止め、User が review で適用する。指示の引用と会話参照を evidence にし、request replay には初回応答を返す |
| `memory_change_withdraw` | 不要になった pending Memory change を理由つきで取り下げる。User の指示で queue された replace（後継の kind が `user_explicit`）は取り下げられない |

Project State 系 Tool は `docs/project-state.md` 12.1 節に記す。

### 7.2 CLI

| コマンド | 内容 |
|---|---|
| `mashu` | 人向け dashboard。Attention / Memories / Work / Settings & health を開く |
| `mashu gui` | 読み取り専用の一覧ページを 127.0.0.1 で配信する。書き込みの経路を持たない |
| `mashu desktop-backend` | デスクトップアプリの子プロセス。標準入出力の JSON 一行ずつで、TUI と同じ人の操作と状態の照会に答える。アプリが付ける `MASHU_DESKTOP_APP=1` が無ければ、エージェントの承認をオンにする要求を拒否する |
| `mashu status` | Active な Memory の総量と容量の使用量（`always` の規則が使う量と、最も重い開き方の二つ）、pending 件数、`ledger` の直近、配信失敗の疑い件数とその経路別の内訳（push された規則、読まれなかった topic、読まれた topic、guard、不明）、action を持つ topic ごとの直近 30 日の発火回数、記録された次の呼び出しの件数と、そのうち変わった割合 |
| `mashu review` / `mashu review --changes` | nomination または Memory change proposal を読み、編集・適用・却下・取り下げ |
| `mashu remember <body>` | User 明示。CLI で即時 active にする経路。本文は 120 字までで、理由は `--why` で evidence に残す。withdrawn / legacy conflict は理由を表示して個別 ID を確認する。`--until` を渡すと Temporary Context を作る |
| `mashu retire <id> --reason <r>` | retire。理由が必須で、`withdrawn` を記録する。似た規則があとで来ると、この理由を見せて確認を求める |
| `mashu restore <id> --reason <r>` | retire された Memory を User の直接操作で復帰する。理由が必須で、retire の記録は履歴に残る。復帰する本文が withdrawn / legacy の Memory と衝突すれば、理由を示して確認する（`--force` で確認済みとして進める） |
| `mashu revise <id>` | 本文の改訂（User のみ） |
| `mashu show <id>` | 記憶・候補・`ledger` の行・Memory change proposal を 1 件、根拠と履歴つきで表示 |
| `mashu memories` | 記憶の一覧。既定は active、`--retired` で retire された Memory とその理由 |
| `mashu pain` | incident の手動記録（CLI から）。`--violated <id>` は守られなかった active Memory を、`--ignored-task <id>` は使われなかった state の Task を、`--ignored-source <file>` は使われなかった指示ファイルや skill を指す |
| `mashu ledger` | `ledger` の閲覧 |
| `mashu guard <action>` | guard の照会。action に結びついた topic の規則を表示し、規則があれば終了コード 2 を返す。PreToolUse フックが読み、呼び出しの文脈に足す。`--outcome same\|changed --topic <name>` は `guard_followed` を書く口で、今のフックは呼ばない |
| `mashu approval [on\|off]` | エージェントの承認の表示と切り替え（User のみ）。オンにするには端末での確認が要る |
| `mashu deliver <id> <delivery>` | delivery の変更。topic へは `--topic <name>` で移す。project へは届く Project ごとに `--project <name>` を繰り返し、挙げなかった Project には届かなくなる |
| `mashu topic` | topic の一覧・作成・編集・削除（User のみ）。active な規則が無い topic だけを消せる。一度も使われていなければ削除し、retire された規則や提案が参照していれば archive する。`mashu topic show <name>` で規則の本文を読む。`--edit <name> --action <act>` で action に結びつけ、`--no-action` で外す。一覧と show は結びついた action を `before: <act>` と示す。`--source <path>`（`--add` / `--edit`）で原典を指し、`--source -` で外す |
| `mashu project` / `mashu folder` | Project の一覧と cwd 対応表（User のみ作成）。`mashu project --remove <name>` は、active な記憶・route・open な Task・未完了の topic・有効な Temporary Context・pending の候補や提案が残る Project を、残っているものを示して拒否する。一度も使われていなければ削除し、過去の記録が参照していれば archive する。archive した Project は一覧から外れ、名前は再利用できない |
| `mashu bootstrap` | push される内容と token を表示 |
| `mashu admin migrate` | migration 実行 |
User の決定にあたるコマンド（`remember`、`retire`、`restore`、`revise`、`deliver`、`review` の `--admit`・`--decline`・`--apply-change`・`--decline-change`、`task close`、`task reopen`）は、標準入力と標準出力が端末でなければ拒否する。`review --withdraw-change` は端末が無くても使えるが、そのときは User の指示で queue された replace を取り下げられない。agent が自分のシェルから User の決定を代わりに実行しないための制限で、意図して端末を用意すれば越えられる。

Review UI は nomination と Memory change proposal の一覧・個別画面を持つ。Memory change の詳細では対象本文、対象 revision、retire の種別、入力済み理由、evidence、conflict、後継または移動先を同時に読める。理由は編集して proposal version を更新できる。`y` で適用し、そのキー操作自体が直接承認になるため二度目の確認は挟まない。withdrawn / legacy の conflict を持つ項目は、最後のページまで表示するまで `y` を受け付けない。理由がどのページに載るかは本文の長さで変わるからである。対象 revision や conflict が表示後に変わっていれば適用を止め、先頭ページに戻して新しい情報を再読させる。容量の判定などで store が拒んだときは、決定にならず同じ proposal に留まり、拒否の文面がその場に出る。

まとめて承認するキーは無い。配信の容量に載せるかどうかは、1 件ずつその根拠を見て決める。決めずに退ける保留（`s`、理由必須）だけは別で、status は pending のまま `deferred_at` と理由を持ち、既定の一覧から外れる。決定ではないので pending の件数も短縮 ID での直接操作も変わらず、`mashu review --all` で一覧に戻る。

dashboard の Memories では active / retired Memory と未失効の Temporary Context を閲覧・検索する。Memory の詳細には evidence、revision history、retire の種別、後継または移動先を含める。User は direct remember、Memory と Temporary Context の編集、Temporary Context の登録と終了、kind を選んだ retire、delivery / topic の変更を 1 件ずつ実行できる。delivery を選ぶ画面は三つの経路をそれぞれ一行の説明つきで並べ、topic は番号つきの一覧から選ぶか、名前・Project・発動条件を入力してその場で作る。提案 review は Attention と `mashu review --changes` から開ける。

`mashu gui` は同じ内容をブラウザで見渡す読み取り専用の経路である。Memory、Temporary Context、Task、pending の nomination と Memory change を本文を省略せずに一覧し、Memory と Task には履歴つきの詳細ページがある。書き込みの経路は持たず、GET と HEAD 以外の要求は 405 で拒否し、各ページの transaction は `BEGIN READ ONLY` で始める。localhost に書き込み口があれば、shell を持つ Agent が User として承認でき、Agent の提案と User の承認の区別（4.1 節）が崩れるからである。待ち受けは 127.0.0.1 に限り、Host header が loopback の名前でない要求も拒否する。

デスクトップアプリ（`desktop/`）は TUI と同じ人の操作をすべて窓の中で行う経路で、review 待ち、Memory change proposal、close 提案の増加を OS の通知で知らせる。画面ごとの判断は表示から切り離した関数（`review_actions`、`memory_actions`、`task_actions`、`application`）に置き、TUI とアプリが同じものを呼ぶ。Task の提案の受け入れは表示した提案と state の時刻が今と一致するときだけ通る。Memory change の適用が古い読みで拒まれたときは、現在の target と conflict に対して提案し直して返す。理由の編集は、表示した proposal の version と target の revision が今と一致するときだけ通る。アプリは `mashu desktop-backend` を子プロセスとして起こし、標準入出力でだけ話す。ポートを開かないので、`mashu gui` が避けた localhost の書き込み口はできない。採用は TUI と同じ `review_actions.admit` を通り、表示した version と一致しなければ採用せず最新の候補を返す。conflict の更新はそのときも commit する。要求は開いたままの接続で処理する。画面が同時に出した要求は 1 つの `batch` として届き、すべて読むだけなら最大 4 本の接続で並べて処理する。前に開いた画面は、前回の結果ですぐ描いてから読み直す。接続は既定で書き込みを拒み（`default_transaction_read_only`）、読むだけの要求は transaction を開かずに文ごとに処理する。BEGIN と COMMIT の往復を省くためで、書き込む要求だけが `BEGIN READ WRITE` で transaction を開く。互いに依存しない読み取りは pipeline mode でまとめて送る。DB が切った接続は開き直して、読むだけの要求ならやり直す。`mashu desktop-backend` 自体は shell から起動できるので、Agent に対する守りは CLI と TUI と同じ強さであり、それより強くも弱くもない。

id を取る引数は、表示される短縮 ID（先頭 8 文字）の前方一致で解決する。一覧が短縮 ID しか出さない以上、完全 UUID しか受け付けない引数は、人に画面外の値を打たせることになる。4 文字未満の前置きと、複数行に当たる前置きは、候補を挙げて拒否する。

`show` は Memory・candidate・`ledger` の行を ID から非対話で読む経路である。dashboard の Memories でも Memory の evidence と revision history を読めるが、candidate と `ledger` の行は対象にしない。`ledger` の参照は記憶が配信の容量を使う理由そのものであり、どちらの経路でも retire の前に確認できる状態を保つ。

## 8. スキーマ（Memory の 13 表）

```
project           Project の一覧。User のみ作成・削除。過去の記録が参照する Project は archive する。Task もここに属する
route             cwd から project への対応表
ledger            痛みの記録。append-only
trace             書き込まれない既存の行だけを持つ。ledger.from_trace も同じ
memory            記憶。active / retired と retire の種別・後継・移動先
memory_project    project の記憶が所属 Project のほかに届く Project
topic             作業の種類ごとの規則のまとまり。名前・Project・発動条件・action・原典（source）。User が作る。Agent は明示指示つきの採用・配信変更に伴ってだけ作る
memory_revision   本文の改訂履歴。append-only
nomination        昇格候補。pending / admitted / declined
memory_change     既存 Memory の retire / replace / restore / redeliver proposal
temporary_context 期限つき条件
temporary_context_project  期限つき条件が所属 Project のほかに届く Project
event_log         全操作の記録。append-only
```

Project State の表と、両者が使う表（`setting`、`schema_migration`、`oauth_code_used`）は docs/project-state.md 13 節に記す。

pgvector と埋め込みモデルは使わない。拡張は pg_trgm のみ。

`memory_nominate` と、採用せずに止まった `memory_admit` が返す nomination は `version` と evidence（根拠の `ledger` の行）のほかに `conflicts`（衝突した retire された Memory の id）を持つ。本文・project・kind・evidence・conflict が変わるたびに version を進め、候補 ID で採用する `memory_admit` は読み取った version を必須で照合する。conflict 配列に外部キーは張らないが、Memory 行は削除されず retire されるだけなので、書いた時点の id は後から必ず解決できる。

`memory_change` は対象 Memory ID と revision、operation、変更内容、根拠、提案者、version、状態、承認根拠、idempotency request ID を保持する。replace 提案は読み取った後継 nomination version を受け取り、後継の本文、Project、kind、evidence、conflicts の snapshot を保持する。提案前または適用前に後継が変わっていれば拒否し、再読と提案更新を要求する。pending の replace 提案の後継は、照合で別の痛みや指示を合流させず、単独では採用できない。replace の提案を却下または取り下げると、後継の候補も declined になり、待ち行列には戻らない。後継の delivery と project は提案に固定し、既定では旧 Memory から引き継ぐ。変更する場合は `successor_settings`（`delivery`・`project_id`、topic なら `topic`）として提案 version に含め、適用 event にも記録する。旧 Memory の retire と後継の採用は同じ transaction で確定する。replace の retirement_kind は `superseded` しか取り得ないので、省略されればそれを補う。

提案の形の誤りは、DB を読む前にまとめて調べ、一度の拒否で全部を返す（MCP では `problems` の一覧）。operation ごとに要るフィールドの欠落、その operation に当てはまらないフィールド、evidence の各項目の不備がこれに当たる。一度に一つずつ返すと、Agent は規則を一つ知るたびに呼び直すことになる。evidence の各項目は、kind が `ledger` か `trace` なら `id`、`artifact` なら `ref` で出所を指し、`observation` に何が分かったかを書く。出所を指さない observation だけの項目は受け付けない。会話の中のユーザーの発言は `ledger` の行を持たないので、`artifact` として `ref` に会話を指す参照を書き、`observation` に発言を引用する。

redeliver 提案は、active な Memory の配信条件だけを `successor_settings` として持ち、本文と ID は変えない。理由は根拠の observation が運ぶので、retire の理由のフィールドは使わない。まだ無い topic を指定するときは、名前と発動条件（`topic_trigger`）と Project を提案に保存し、適用する transaction の中で topic を作る。適用時に同じ名前の topic が別の発動条件か Project で作られていれば拒否し、再読と提案更新を要求する。Agent はこの経路で配信の振り分けを提案し、User は review で 1 件ずつ `y` を押すか、明示指示で適用させる。`event_log` には retire の種別・理由・移動先・actor と別の承認出所を判断時点の記録として保存する。承認出所は認証情報ではない。

User が配信条件の変更だけを明示に指示したときは、`memory_redeliver` が一回の呼び出しで済ませる。対象の現在の revision を読み、指示の引用と会話参照を artifact の evidence にした redeliver 案を作り、同じ transaction で適用する。残る proposal・承認出所・event は案の作成と適用を別々に呼んだ場合と同じである。Project を省くと、always と project は Memory の Project を引き継ぎ、既にある topic はその topic の Project を取り、新しい topic は全セッションに見出しを載せる。request ID の再送は初回の結果を返し、同じ request ID を別の変更や `memory_change_apply` に使うことはできない。

User が retire / replace / restore を明示に指示したときも、`memory_change_instructed` が一回の呼び出しで済ませる。二回の呼び出しに分けると、Agent が対象の revision と更新時刻を写し、指示を evidence の形に組み直すことになり、その形の誤りで提案が拒否されやすいからである。サーバーが対象の現在の revision と更新時刻を読み、replace なら後継の本文（120 字まで）と `why` から候補を作り、指示の引用と会話参照を artifact の evidence にした案を作って同じ transaction で適用する。残る候補・proposal・承認出所・event は、候補の作成、案の作成、適用を別々に呼んだ場合と同じである。replace の後継は似た pending 候補に合流させない。合流すると User が指示していない本文を採用することになるからである。retire は種別を取らず `withdrawn` を記録する。移動先の Temporary Context を指す relocated は案の経路に残す。後継や復帰する本文が、withdrawn / legacy として retire された Memory と衝突し、その conflict に触れた指示が無ければ、何も書かずに conflict を返す。withdrawn / legacy として retire された Memory の復帰には、その retire に触れた `reversal_instruction` も要る。会話参照に含まれるホームディレクトリは `~` に書き換えてから検査する。それ以外の禁止パターンはフィールドの名前を示して拒否する。Agent 自身の変更案は `memory_change_propose` で pending に置く。

書き込みは直列化する。複数の MCP プロセスと CLI が同じ知識状態に同時に書くので、容量の判定と候補の生成は advisory lock を取ってから行う。取らなければ、容量の残りが 1 件分しかないときに、二つの書き込みが同時にそれを使えてしまう。

**ただし lock だけでは候補の重複は防げない。**lock が防ぐのは同時到着だけであり、日をまたいで逐次に届く「同じ穴」は素通りする。重複防止の本体は 4.1 節の照合、すなわち候補生成前の pending 照合と evidence の追加である。lock はその照合と生成の間に別のプロセスが割り込まないことだけを保証する。

照合と書き込みの間で候補が確定されることは起こりうる（確定は別の lock を取る）。その場合 evidence の追加は失敗を投げず、候補が無かったものとして扱う。報告された痛みは事実であり、タイミングの事故で失われるのが最悪の答えだからである。最悪の場合に生まれるのは重複候補一つで、それは人が却下できる。

## 9. 持たないもの

| 持たないもの | 理由 |
|---|---|
| セッション終了時の抽出 / 常駐 worker / sweeper | 投機的な捕捉は入口の基準（2 節）に合わない |
| pgvector / 埋め込み | Agent 用の検索が無い。照合は pg_trgm で足りる |
| Agent 用の検索 | 全量 push と topic の二段構造（5 節）が代わる |
| 未審査の知識の配信 | 確定していない知識は配信しない。信頼境界を単純に保つ |
| まとめて行う Review | 入口で量を絶てば要らない |
| 点検期日 / 期限切れの項目の一覧 / 類似対の検出 | 容量内に収まった Active な Memory 全体は人が目視できる（4.3 節） |
| 汎用の Entity / Version / Proposal の表 | memory + revision + nomination + memory_change で足りる |
| 作業状態 | Project State が別の種類のデータとして持つ（`docs/project-state.md`） |
| 知識の type 体系 | 実証で入るものに分類は要らない。必要になったら足す |

## 10. 成功条件と、誤りだったと知る方法

成功条件。

- Review に使う時間が週数分以下に収まる
- 記憶が入ったあと、同じ痛みの再発が `ledger` 上で止まる
- bootstrap の内容を User が全行把握できている（容量が機能している）

このコンセプトが誤りだったと知る方法。

- **三度目の痛み**が観測される。記憶が active なのに同じ穴で再発したなら、配信（push / topic / guard）が機能していない。入口ではなく配信を疑う。**これは人の気づきに委ねない。**`pain_report` が active な Memory に閾値以上で当たった時点、または報告者が `violated_memory_id` でその Memory を名指した時点で候補生成を止め、`delivery_failure_suspected` を event_log に残し、`mashu status` が直近 30 日の件数を出す（3 節）。反証条件が観測量になっていなければ、それは反証条件ではなく願望である
  - 疑うべきものは二つある。ひとつは配信経路の選択（bootstrap で読んだ規則が数十ターン後の判断の瞬間に効いていないなら、その規則は action を持つ topic へ移すべきだった）。もうひとつは文言（規則が、それが効くべき瞬間に自分のこととして認識されない書き方をしている）
  - topic の規則に当たった痛みは、痛みを報告した MCP セッションがその topic を読んでいたかどうかを event に残し、`mashu status` が経路別に数える。読まれずに外れたなら、疑うのは topic の発動条件の文言である（Agent がいまの作業をその条件に結びつけられなかった）。読まれたのに外れたなら、疑うのは規則の文言か、判断の直前に出す action が要る規則だったかである。action を持つ topic の規則が読まれずに外れた痛みは、`guard` の経路に数える。疑うのは、tool call を action に対応づける規則が、その判断を実際に運ぶ呼び出しを捉えているかである。CLI から報告された痛みはセッションが分からないので「不明」に数える。ただし action を持つ topic の規則は、読まれたと分かる場合を除いて guard に数える
- 初回の痛みのコストが頻発して耐えられない。そのときは実証の基準を緩める判定材料になる
