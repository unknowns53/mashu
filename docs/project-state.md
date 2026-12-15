# Mashu Project State 仕様

**Mashu は、覚えておくべきことと、いまやっていることを、同じ窓口から見えるようにする。ただし両者を同じものとしては扱わない。**

Memory の中核原理

> 忘却による損害が実証された知識だけを常設化する

は Project State があっても変わらない。Project State は、Memory とは種類の異なる情報である「現在の作業状態・試行・判断」を扱う。

本書は Project State と、bootstrap・token budget の統合を定める。Memory の schema と信頼境界は `docs/memory.md` に記す。

## 1. なぜ Project State を持つか

**作業状態に置き場が無いと、作業状態が Memory の入口に押し寄せる。**「この化合物だけ `_reopt2` が最終構造」「パイプラインの置き場所」のような、恒久規則ではなく特定プロジェクトの現況に属する事実は、やがて古くなる。プロジェクトが進めば最終構造の枝番も置き場所も変わるが、Memory の retire は人の手作業である。こうした事実が Memory に入ると、古くならないことを前提にした Memory の容量を、やがて古くなる事実が使う。

**作業状態が分散していると、セッション再開のたびに現在地を拾い直すことになる。**複数マシン・複数 CLI で運用すると、現在どこまで進んだか・何を試して駄目だったか・なぜ今の方針なのかは、git 履歴・repository 内文書・Obsidian・過去の会話に分散し、Agent が一つの窓口から復元できない。

ただし「再開の失敗が誤った作業を生んだ」という incident の記録はまだ少ない。そこで 15 節の反証条件に stale-state incident と再開コストの指標を含め、この判断そのものを運用で検証可能にする。

作業日誌 Markdown への統合は採らない。Agent が追記を続ける自由文書は数万行の履歴になり、読む側の予算を必ず破る。

## 2. 二種類の情報

Mashu 内には保存目的の異なる二種類の情報が存在する。

```text
Mashu
├── Memory          忘れると実害が出ることが実証された恒久知識（docs/memory.md）
└── Project State   現在の作業状態・試行・判断・成果物参照（本書）
```

この二者を共通の knowledge 型へ一般化しない。`type = memory / task / state` のような万能 Entity は作らない。

時間的意味も混同しない。

| 情報 | 主張していること |
|---|---|
| Memory | 今後も守るべき |
| Current State | この日時にそうであると最後に確認された |
| Ruling | User がこの日時にこう決めた（User の言葉つき） |

## 3. 境界の扱い

**Product boundary は統合する。**repository・PostgreSQL・migration・MCP server・CLI・Project/Route・bootstrap・event_log・token budget・PII 拒否・短縮 ID 解決は一つであり、ユーザーと Agent からは `mashu` 一つだけが見える。

**Semantic boundary は分離する。**Memory と Project State は同じテーブルにも同じ lifecycle にも入れない。

| | Memory | Project State |
|---|---|---|
| 主目的 | 恒久的な失敗防止 | 作業の継続 |
| 入口 | 損害の実証 | 作業の発生 |
| 主な書き手 | User の直接操作、または明示指示を運ぶ Agent | Agent |
| 決定境界 | Agent 独自の案は pending。明示指示の実行は出所を記録するが、server は真正性を認証しない | 日々の state 更新に都度の承認は不要 |
| 寿命 | 原則恒久 | 短い |
| 更新 | 稀 | 頻繁 |
| 古くなることへの対策 | 入口を絞る | lease による退場 |
| bootstrap | 全量 push | active Task の索引 card のみ。Current State 全文は `task_get` |
| 履歴 | revision | ruling と終了（定着・上書き・取り下げ）、close 時の checkpoint |
| 終了 | retire / replace / restore。理由と retire の種類（`retirement_kind`）を記録 | close（User）/ dormant（lease） |

Project State から Memory への昇格経路は作らない。作業中に恒久規則が見つかったなら、それは通常どおり `pain_report` の実証経路か、User の明示指示による `memory_admit` を通る。

### 3.1 信頼境界 — 明示指示と Project State の継続更新

Memory の信頼境界は `docs/memory.md` 4.1 節に定める。Agent は自分の判断で恒久 Memory の採用、retire、置換、復帰を行えない。Agent が独自に考えた変更は根拠つき proposal として pending に置く。一方、会話中のユーザー明示指示を Agent が運ぶ場合は、その指示を `user_instruction` として記録して同じセッションで実行できる。actor は Agent のまま残す。短い原文と会話参照は監査用であり、サーバーが指示の真正性を認証するものではない。Agent の有用性判断・confidence・ユーザーの沈黙は承認ではない。

Project State は性質が異なる。ただし User の裁定（5.4 節）だけは Memory と同じ側に置き、User の言葉なしには書けない。Agent が書いた Current State のうち Task 名・goal・status・詳細件数からなる索引 card は、人の review を経ずに次のセッションの bootstrap へ push される。approach・open questions・blockers・next actions の本文は `task_get` で明示取得する。

都度の承認を省く理由は、作業状態の性質にある。頻繁に変わるものに毎回人の確定を要求すれば書かれなくなり、書かれない state は存在しないのと同じである。恒久 Memory はこの性質を持たず、明示指示のない Agent の変更は proposal のまま残す。

緩和の被害は三方向から bound する。

1. **サイズ** — bootstrap card と Current State 全文には別々に store が強制する hard limit がある（5.3 節）。長大な誤情報は物理的に書けず、詳細が常時注入を膨らませることもない
2. **時間** — Activity Lease（7 節）により、活動の証拠が絶えた state は bootstrap から退場する
3. **提示** — 正しさそのものは bound できないので、配信の形式で受ける。**Task card は「現在の真実」の顔で配信しない。**card には必ず最終確認日時を添え、「YYYY-MM-DD に最後に確認された索引」として提示する。Memory（今後も守るべき規則）と同じ顔をさせず、着手前の `task_get` を要求する

Current State は、書き忘れても誤った情報が生まれない、という性質を持たない。セッションが作業したのに state を更新しなければ、次のセッションには古い card が届く。日付の明示はこの失敗を無くすのではなく、**受け手が古さを判定できる形にする**ための最低限である。Agent は card だけで着手せず、完全な task_id で `task_get` したうえ、日付が古ければ repository と artifacts で裏を取る。この規律は bootstrap と server instructions の両方が運ぶ。

## 4. Single storage ではなく single view

Mashu は外部成果物を吸収しない。Git・Obsidian・repository 文書・実験データは、それぞれの場所が正本であり続ける。Mashu が持つのは「現在どうなっているか・何を試したか・なぜそうしたか・原典はどこか」だけである。

```text
result:   parser の error handling を実装
evidence: git commit 9d12f5a
```

で十分であり、diff・コード本文・ログを Mashu に複製しない。これは禁止事項として schema で強制する（5.4 節の文字上限がその実装である）。

## 5. Project State subsystem

構成要素は Project、Task、Current State、Ruling、Checkpoint、Artifact Reference の六つである。

### 5.1 Project

Task の所属単位であり、そのフォルダで開いたセッションに届く規則と Task card の境界でもある。通常は repository または研究単位に対応する。Task は `task.project_id` で Project を指す。

active Task card はその Task の Project のセッションにだけ配信し、unrouted session には配信しない。全セッションに届く Task は持たない。どの route にも当たらないフォルダのセッションには、bootstrap の `project_instruction` で、Project の規則と Task card が届いていないことと、`session_bootstrap` に `project` を渡せば読めることを返す。チャットのゲートウェイのように、サーバをどの Project のフォルダでもない場所で起動するクライアントのためである。名指しした Project は引き継がれないので、`project` を取るほかの tool にも渡す。「無視するフォルダ」はユーザーが選んだ結果なので、この文を返さない。CLI の `mashu bootstrap` もこの文を出さない。SessionStart hook がその出力の前に「session_bootstrap は済んでいる」と書くからである。`task_create` は `project` を省くと、セッションの cwd が属する Project に Task を置く。デスクトップアプリの作成フォームと `mashu project --add <name> --folder <path>` は、Project と、そのフォルダから Project への route を同じ transaction で登録する。フォルダの追加と「無視するフォルダ」への登録も含めて、そのフォルダが別の Project か無視の側に属していれば上書きせずに拒否する。保管された Project の Task は reopen を拒否する。open に戻しても書き込めないからである。Current State 全文は Project にかかわらず、Task IDを指定した `task_get` にだけ返す。

### 5.2 Task

一回の chat request ではなく、**継続して状態を保持する意味的な作業単位**である（例: 「schema 実装」「文献調査」「ポスター改稿」）。

保存される status は `open` / `closed` の二つだけである。active と dormant は保存されず、lease から導出する（7 節）。

**生成時に重複照合を行う。**nomination が pending の候補と照合して同じ内容の二重登録を防ぐのと同じ理屈で、`task_create` は生成前に既存の open な Task（dormant 相当を含む）と名前・goal を pg_trgm で照合する。閾値以上の一致があれば新規作成せず候補を返し、Agent に既存 Task の継続か明示的な新規作成かを選ばせる。これが無いと、Agent が `task_search` で既存 Task を見つけ損ねるたびに Task が分裂し、state が二箇所に育つ。

### 5.3 Current State

Task の「今」だけを持つ。履歴を書かない。状態が変われば**置換**し、古い記述を残さない。

置換はフィールドごとに行う。渡したフィールドは丸ごと置き換え、省いたフィールドは前の値を保ち、空文字か空リストを渡したフィールドは空になる。フィールドの中身へ継ぎ足すことはしない。goal と approach はめったに変わらないので、全フィールドの送信を求めると、status だけを書き換えるつもりの呼び出しが、エラーを出さずにこの二つを消してしまう。

```text
goal / approach / status_text / phase / open_questions / blockers / next_actions / updated_at / updated_by
```

phase は作業がいまどの段階にあるかを `planned`・`working`・`verifying`・`waiting_user`・`waiting_external`・`blocked` の一語で示す。lifecycle（open / closed と active / dormant）、close proposal、blockers とは独立で、どの値からどの値へも変えられる。省けば前の値を保ち、空文字で未指定へ戻り、列挙外の値は拒否する。この列が無いときに書かれた state と、誰も指定していない state は NULL（未指定）であり、Mashu は推測で埋めない。Agent は書くことになっていた checkpoint に、離れる時点の phase を添える。分からなければ省き、phase を変えるためだけには書かない。close しても値は残すが、closed Task の表示には出さない。close で固定する checkpoint は phase を持たない。

**hard limit は store が強制する。**「簡潔に書け」という指示は情報量制御にならないので、DB / service 層で拒否する。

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

goal と status は Project の全セッションへ card として push されるので、他のフィールドより短く抑える。status を「何をしたか」の日誌にすると、コミットのハッシュ・パス・測定値が並び、一つの Project の Task card の予算を使い切る。status は Task がいまどこにいるかを一、二文で言うためのフィールドで、したことは git log、コミットやパスは Artifact Reference、残りの作業は next_actions が持つ。上限は書き込む値にだけ掛け、書き換えずに引き継がれた値には掛けない。上限を締める前に書かれた state を、別のフィールドの更新のたびに書き直させないためである。DB の CHECK 制約はそのため 0004 の広い上限のまま残す。

上限の値は実測に合わせて変えてよい。bootstrap card は Task 名・goal・status・phase（指定時のみ）と、approach / open questions / blockers / next actions が存在することを示す件数だけから作る。full detail は全フィールドを含むが常時配信しない。長文が必要なら原典を Artifact Reference に置く。

**上限までの距離を書き手に返す。**上限は拒否されて初めて知るものにしない。`task_get` と MCP の `task_create` / `task_checkpoint` の成功応答は `card_tokens`・`card_limit`・`card_remaining`・`detail_tokens`・`detail_limit` を含む。card 上限を超えた書き込みは、`field`・`limit`・`actual`・`unit`・`over_by` と、card の token を Task 名・goal・status_text・phase（指定時のみ）・詳細件数・行 overhead に割り振った `breakdown` を構造化して返す。内訳の合計は card の token 数に一致するので、Agent はどのフィールドを何 token 削れば通るかを試行せずに知れる。MCP の write がこの理由で拒否されたときは、本文を保存せず、拒否された書き込みの transaction とは別に `task_card_write_refused` を event_log に記録し、応答の `refusal_recorded` で記録できたかを示す。

フィールドごとの上限（文字数と件数）は、書き込みの前に全フィールドへかけ、超えたフィールドすべてを一度の拒否で `problems` と `over_limit`（`field`・`limit`・`actual`・`unit`）に並べて返す。一フィールドずつ拒否すると、Agent は超えたフィールドの数だけ往復する。上限の値は MCP の Tool 説明にもコードの定数から載せる。

MCP で全文の state を返すのは `task_get` だけである。検索結果、重複候補、楽観チェックで返す現在の state、write の成功応答は card view、つまり goal・status_text・phase（open で指定時のみ）・詳細の有無と件数・`updated_at`・`updated_by` だけを返す。全文を write の応答で返すと、読んだつもりのない state が文脈に積もり、card と full detail を分けた意味が薄れる。

**追記は一箇所だけ許す。**`append_next_action` は next_actions に 1 件足すだけで他のフィールドに触れない。呼び出すのは痛みの記録（9 節の `work`）であって、state を読み終えたセッションではない。痛みは痛かった当人がその場で書くものである。置換は next_actions を丸ごと置き換え、読み取り時の `updated_at` も要求するので、置換で書かせれば、報告は既存の next actions を消すか、state を読みに行く往復のせいで行われないかのどちらかになる。上限・入口拒否・予算判定は置換とまったく同じものを通すので、追記で書ける state は置換でも書けた state に限られる。追記も `updated_at` を動かすため、追記前に読んだ置換は楽観チェックで拒否される。

**並行する置換は楽観チェックで受ける。**複数セッションが同じ Task を同時に更新しうる。`task_checkpoint` と User の state 編集は読み取り時の `updated_at` を添えて置換し、不一致なら拒否して現在の state を返す。この照合をせずに last-writer-wins で上書きすると、並行セッションの一方の作業が、何の記録も残さずに消える。

**予算境界の挙動も store が持つ。**Task card の予算は Project ごとに独立し、書き込みではなく配信で効かせる（8 節）。書き込みで拒否すると、Agent が Task を作るたびに予算が埋まり、拒否は「Task を close してほしい」という依頼として User に回るだけだからである。書き込みは拒否せず、bootstrap が最後の活動の新しい順に card を予算まで載せ、残りの Task は短い id・名前・最後の活動日だけを別の小さな予算の中で並べる。書き込みの応答は `card_share` を返し、その `unseated` が card を失った Task を名指す。別 Project の card は競合しない。full detail の本文はこの配信予算を消費せず、1 Task 800-token の上限で別に bound する。1 枚の card の 200-token の上限は、書き込みで拒否する。予算を超えたぶんを、書き手に知らせないまま切り詰めることはしない。

ただし**その Task 自身の card を小さくする書き込みは、予算を超えている状態からでも通す**。予算は設定値であり、card の重さは配信の形から計算されるので、どちらも誰も行を書き換えていないのに変わりうる。つまり書き込みを経ずに予算を超えた状態が成立する。そこで一律に拒否すると、他の active Task だけで予算を超えている場合、対象を空にしても総量が予算を下回らないため拒否される。「他を縮めろ」と言いながらその縮約自体を拒むので、抜け出す手段が無くなる。入口拒否の思想は保ったまま、card を縮めて予算に近づける書き込みだけを通す。

### 5.4 Ruling（User の裁定）

Task が Current State のほかに次のセッションへ渡すのは、User がその作業について決めたこと、退けたことだけである。

```text
ruling:              task_id / ruling / user_instruction (300) / created_at / created_by
ruling_withdrawal:   ruling_id / user_instruction (300) / created_at / created_by
ruling_settlement:   ruling_id / settled_in (500) / note (300) / created_at / created_by
ruling_supersession: ruling_id / supersedes_id / created_at / created_by
```

`ruling` は Agent が User の決定を書き直した文、`user_instruction` は User の言葉の短い原文で、どちらも必須である。原文は Memory の `user_instruction` と同じく監査のための記録で、server は真正性を認証しない（3.1 節）。Agent 自身の判断は ruling にならず、置き換え式の approach に書く。

**なぜ Agent に追記させないか。**Agent が試行（attempt）と判断（decision）を承認なしに追記し、有効な decision を毎回 `task_get` で返す形では、次のことが起きる。Memory の流入は User が一件ずつ通すので User の速さで頭打ちになるが、Task への流入は書き手の Agent が「次に要るか」を自分で判定するので、測定を回す Task では一日に十数件ずつ積もり、User が読んで裁ける量を超えた。件数の上限を掛けても、何を外すかは書き手が決めるので、Agent は関係のない古い決定を置き換えて枠を空け、1 件に何件分も詰め込んだ。さらに、Agent が自分で決めた測定の条件が User の決定と同じ「有効な決定」の形で返り、次のセッションはそれを合意済みの仕様として読んだ。一方で、試行の記録は要る場面で読まれず、Agent はセッションログを読みに行った。試行錯誤の正本はセッションログとプロジェクトの文書であり、Mashu に写しを持つ理由が無い。

**枠の大きさは User が決める。**一つの Task が持てる有効な ruling の件数（`ruling_count`、既定 10）と、ruling 1 件の字数（`ruling_chars`、既定 120）は、設定画面の「配信」にある「配信量の上限」で変えられる。件数の上限を超える書き込みは、同じ書き込みで終了する（定着・上書き・取り下げ）数が足す数以上でない限り拒否する。上限は書き込み後の件数に掛け、件数を増やさない書き込みは上限を超えた状態からでも通す。User が上限を下げても、すでにある ruling は消さない。拒否は `ruling_cap_refused` として event_log に数える（15 節）。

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

kind は `git_commit` / `git_branch` / `file` / `document` / `obsidian` / `issue` / `dataset` / `log` / `url` / `other`。本文は保存しない。Agent は `task_checkpoint` の `artifacts` として書く。参照は Task に結びつき、どの書き込みで作られたかは `task_state_replaced` の event が持つ（5.6 節）。

### 5.6 Checkpoint

Agent が次のセッションへ作業を引き継ぐために打つ。渡すのは、User の裁定とその取り下げ、外部成果物の原典、goal・approach・blockers の変更、作業を止めるときと中断するときの状態である。進捗、試行の結果、測定、退けた案、次の一手の変更は渡さない。それらは commit とプロジェクトの文書が持つ。`task_checkpoint` は **Agent が Task の state を書く唯一の動詞である**。渡したフィールドだけを置き換え、省いたフィールドは前の値を保ち、空文字か空リストでフィールドを空にする。`name` を渡せば Task 名も変える（重複照合つき）。

**一つのセッションが一つの Task に書くのは、作業を止める前の一度とする。**作業の途中で受けた裁定もこの一度で書き、書くのはその時点でコードにも文書にも入っていない裁定だけにする。セッションの中で実装まで済んだ決定は commit が持ち、同じ内容の ruling を次のセッションが読む理由は無い。設計を詰めている間は裁定が二転三転し、そのたびに書くと、append-only の ruling に途中の案が残る。測定を回す Agent も数分ごとに status と次の一手を変え、そのたびに書く理由があると判断しやすい。そこで tool の説明で、すぐにまた書きたくなった内容は進捗か測定か固まっていない裁定なので、その場で commit か文書へ置くよう指示する。続けて書いた二回目に警告も拒否も付けない。拒否すると、一回目のあとに User が下した裁定が次のセッションへ配信されない。書き込みの event には MCP server のプロセスごとの id を session として記録し、同じセッションが何度書いたかを後から集計できるようにする。

裁定・上書き・定着・取り下げ・外部成果物の原典は同じ呼び出しの `rulings`（任意で `supersedes`） / `settle_rulings` / `withdraw_rulings` / `artifacts` で渡す。state の置換とそれらの追記は一つの transaction で行い、文字上限・件数の上限・入口拒否・kind・終了対象の整合・楽観チェック・予算の検査は最初の行を書く前にすべてかけ、形の誤りと上限の超過は行とフィールドをまたいで一度の拒否にまとめて返す。一行でも拒否されれば state も履歴も書かない。履歴を書くための動詞を別に覚えさせずに済む。

**呼び出しのたびに state のスナップショットを保存しない。**写しはほとんど読まれず、添える what_changed は commit log の言い直しになるからである。代わりに、任意の `what_changed` と、同じ呼び出しで書いた ruling・取り下げ・artifact の id を `task_state_replaced` の event に残す。Ruling と Artifact Reference はもともと Task に結びついているので、それで足りる。

スナップショットの保存は close のときだけ行う（6 節）。close は終了時点の Current State と、close の outcome と理由を what_changed に持つ checkpoint 行を一つ作る。

```text
what_changed / 保存時点の Current State / evidence (artifact 参照。close 以外で保存された既存の行だけが持つ) / created_at / created_by
```

Checkpoint は append-only の履歴であり、bootstrap には載らない。既存の行も消さず、`task_get` の `checkpoints` 展開と Work 画面で読める。そして **`task_checkpoint` は Task の終了ではない**。

### 5.7 要約を永続化しない

session summary・daily summary・進捗レポートの類は保存しない。必要なら Current State・Ruling・Artifact Reference からその場で生成し、生成物を新しい正本にしない。要約の要約が育つと、読む側の予算を破る。

## 6. Task の終了 — close は人だけ

Task の完了を Agent に推測させない。Agent が「実装は完了したと思われる」と判断しても `closed` にはできない。User が最後の手作業をする、User が結果を見て判断する、Agent が完了条件を誤認する、Agent の担当範囲だけが終わる、といった誤判定の形があるからである。

```text
mashu task close                     決定の画面。open な Task を一覧し、1 件 1 打鍵、立っている提案はまとめて 1 確認
mashu task close <id>... --outcome   outcome: completed / abandoned / superseded
```

close 時は最終 checkpoint を固定して残し、Task を bootstrap から除外する。state のスナップショットを保存するのはこのときだけで、行は終了時点の Current State と、`closed as <outcome>: <理由>` の what_changed を持つ（5.6 節）。理由は提案と同じく 500 字までで、接頭辞を足して what_changed の上限 500 字を超える分は what_changed の写しだけを切り詰める。全文は task の close_reason と、`task_closed` の event の detail に残る。reopen は close_reason を空にするが、event の全文は残る。ruling / artifact と過去の記録は保持する。closed の再開は `mashu task reopen <id>`（User のみ）。

### 6.1 Close Proposal — 判定は渡さない、転記だけ消す

原則が禁じているのは Agent が終了を**決める**ことであって、終了したと**言う**ことではない。両者を一緒に禁じると、Agent が status_text に「閉じてよい」と書き、User はその文を読み直し、ID をコピーし、そこに既に書かれている outcome を打ち直すことになる。18 件なら判断 18 回ではなく、判断 18 回と転記 18 回だ。消せるのは後者だけである。

そこで Agent は `task_propose_close`（outcome と理由、理由は必須）で提案だけを置く。提案は Task の open / closed に一切影響せず、lease も延長しない（完了に見える Task を opening の先頭に留めてしまうため）。提案が立った状態で User が同じ outcome で close し、自分の理由を書かなかった場合、提案の理由がそのまま close_reason になる。同意した文をもう一度打たせないためである。outcome が違えば User は提案に反対したのだから、その理由は記録しない。

提案は `task_state.updated_at` を控える。提案後に state が書き換えられていれば「追い越された提案」として表示され、決定の画面では 1 打鍵での受理ではなく確認を挟む。画面と repository が食い違っていると分かっている唯一の形だからである。

決定の画面の `y` は、追い越されていない提案をすべて一度に受理する。閉じる Task の件数と ID、名前、提案された outcome を一画面に並べ、確認は一度だけ取る。各 Task は 1 件ずつの受理と同じ経路で閉じ、提案と state を transaction 内で再照合する。追い越された提案は残して 1 件ずつの判断に回す。途中で一件が失敗したらそこで止め、閉じた分はそのまま残す。提案はたいていそのままの outcome と理由で受理されるので、1 件ずつの打鍵は判断ではなく転記になるからである。

## 7. Activity Lease — 沈黙は完了ではないが、現在でもない

close を User に強制すると、忘れられた Task が、事実と合わなくなった state を永久に push し続ける。かといって沈黙を完了と解釈すれば、Agent に終了判定をさせないという 6 節の原則が裏口から破れる。この間を lease で取る。

open な Task は `last_activity_at` と `active_until` を持つ。`task_checkpoint` / User の state 編集と `task touch` が lease を延長する。逆に、デスクトップアプリの休止（`task.pause`）は `active_until` を現在より前にして、その場で dormant にする。既定は 14 日とし、計算のキュー待ちや査読待ちで正当に週単位の空白が生じる研究のリズムに対して短すぎるかどうかは、reactivate の頻度（15 節）で較正する。

**dormant は保存された状態ではなく、導出される状態である。**

```text
active  = open かつ now() <= active_until
dormant = open かつ now() >  active_until
```

遷移処理・常駐 worker は存在しない。読み出し側（bootstrap・task list）が判定するだけである。これにより「active→dormant の遷移の競合」という問題そのものが消え、reactivate は `task touch`（lease の再延長）と同じ操作になる。

dormant の意味は「終了した」ではなく「**現在進行中である証拠が一定期間観測されていない**」である。

```text
silence ≠ completion
silence = absence of evidence for current activity
```

dormant な Task は bootstrap に載らず、履歴は保持され、明示検索と reactivate が可能である。dormant の Current State を返すときは「Last known state as of YYYY-MM-DD」と明示し、現在の真実として提示しない（3.1 節の提示規律の一貫）。

これで「User が README を直して close を忘れた」ケースは、14 日後に自動で bootstrap から消え、勝手に completed にもならず、後日検索すれば「この日が最後に確認できた状態」と返る。**終了を正しく判定できなくても、古くなった working state を配信し続けない。**

## 8. Bootstrap と token budget の統合

`session_bootstrap` は一箇所で全 persistent context を組み立てる。返す順序は

```text
1. Memory: always
2. Memory: 現在 Project
3. topic の見出し（名前・規則数・発動条件。本文は memory_list(topic=...) で読む）
4. active Task の bootstrap card（完全な Task IDと最終確認日時を明示）
5. Temporary Context
6. pending nomination 件数
```

approach / open questions / blockers / next actions の本文、および Ruling / Checkpoint / Ledger / dormant / closed は載らない。card は有効な ruling の件数だけを details に出す。

Task card は Task 名・goal・status と、指定されていれば phase をラベルつきで運び、approach / open questions / blockers / next actions は本文でなく存在と件数だけを示す。card は作業を開始するための state ではなく、どの Task の詳細を取得するか選ぶ索引である。各 row は MCP がそのまま `task_get` に渡せる完全な `task_id` を持ち、bootstrap 全体も「着手前に task_get」を明記する。これにより、存在を忘れて検索できない問題は card の push で防ぎ、詳細の常時注入は避ける。

既定の hard cap は次のとおりで、実測で較正する。User は設定画面の「配信」にある「配信量の上限」で一つずつ変えられ、値は `setting` テーブルに置く（README の容量の節）。環境変数は既定値だけを差し替える。外側の予算に含まれる予算（always と Memory、Memory・Task cards・Temporary と TOTAL、card 1 枚と Task cards・Task detail）は、外側を超える値にできない。TOTAL に入る Memory・Task cards・名前だけの行（card overflow）・Temporary は、和も TOTAL を超える値にできず、超える保存は拒否する。bootstrap はこの上限を理由に配信を削らない。

```text
TOTAL            4000 tokens
  Memory         2000（always は 800 まで。各 Project は always と合わせて 2000 まで。topic の見出しを含む）
  Topic body      800 / topic（非配信）
  Task cards      800 / session（200 / Task。新しい順に載せ、残りは名前だけを 200 まで）
  Task detail     800 / Task（非配信）
  Temporary       400
```

重要なのは、**Agent に押し込まれる総量を Mashu が一元管理し、subsystem が互いの予算を暗黙に借りない**ことである。Task card の予算が余っていても Memory がそれを恒久的に使うことはなく、その逆もしない。Memory の容量は admission 時に、Task card は 5.3 節のとおり配信時に判定する。Memory は User が採るものなので入口で絞れるが、Task は Agent が作るので、入口の拒否は User への依頼にしかならないからである。`mashu status` は card の全 Project 合計ではなく、最も重い Project の active な card の合計を配信の予算と並べて表示する。full detail は「入りきらないため検索へ落とす」のではない。存在と取得先を必ず push したうえで、選んだ Task の既知の IDから決定的に pull する。Memory は存在自体を忘れるため本文 push が必要だが、Work は card が取得契機を運ぶため、この二段構造を取れる。

guard（`docs/memory.md` 5.2 節、action を持つ topic）は Durable Memory の配信機構であり、Project State はそこに使わない。

## 9. 書き込み規律 — Agent が覚える動詞を最小にする

Agent の書き分けは次の三行に収まるように設計する。これを超える規律は server instructions に載せても守られない。

```text
痛かった                  → pain_report
User が覚えてと言った     → memory_admit
次のセッションへ引き継ぐ  → task_checkpoint
```

task_checkpoint の `rulings` は User がその作業について決めたことを User の言葉つきで渡す引数であり、Agent の判断や発見を書く場所ではない。独立した動詞にはしないので、上の三行は増えない。

**痛みの答えには二つの形がある。**痛みを防ぐものが、毎回持っているべき規則とは限らない。一度直せば以後は何も覚えなくてよい変更 ＝ 作業は、規則ではない。

```text
毎回持っていないと再発する    → prevention_kind=rule（既定）。候補になり、Memory に採るかを人が決める
一度直せば終わる              → prevention_kind=work。候補にならず、task の next_actions へ入る
```

`prevention_kind=work` は review を回避する経路ではない。`ledger` の行はどちらの場合も書かれる。忘却によってどれだけの損害が出たかを数えるのは `ledger` だからである。変わるのは、review の対象に何を載せるかだけである。review でできる操作は確定・却下・保留の三つで、そこに「やる」は無い。作業を review の対象に載せると、確定も却下もできない項目が、Memory に採られるのを待ったまま残り続ける。`work` の `ledger` の行は自分では候補を作らず、後の報告に対して類似する `ledger` の行として示されるだけである。

`task_id` を伴わない `work` は拒否せず記録し、**「どこにも提出されていない」と名指しして返す**。`ledger` の行は `filed_task` が NULL のまま残るので、後から未提出の作業を数えられる。Task を立てていない場面で痛みの記録そのものが失敗する方が高くつく、という判断である。

記録漏れは起こる前提で設計する。checkpoint が打たれなかったセッションの被害は「次のセッションが古い日付の state を見て、裏を取りに行く」であり（3.1 節）、誤情報の自動生成より安全側にある。記録率は instructions と hooks（Stop フックでの促し等）で改善するが、記録の強制はしない。

書き込み権限の全体は次のとおり。

| 書けるもの | Agent | User |
|---|---|---|
| pain / nomination | ○ | ○ |
| task 作成・state・checkpoint・artifact | ○ | ○ |
| ruling の記録・上書き・取り下げ | User の言葉を運ぶときだけ | デスクトップアプリから追加・上書き・取り下げ可 |
| ruling の定着（`settle_rulings`） | 正本参照（`settled_in`）を添えるときだけ | デスクトップアプリから定着可 |
| task close / reopen | × | ○ |
| close proposal（提案のみ・決定ではない） | ○ | ○（取り下げ） |
| Memory admission / retire / replace / restore / redeliver | 明示指示どおりの実行、または pending proposal | 直接操作 |
| Memory revise | × | ○ |
| Temporary Context | × | ○ |
| Project / Route | × | ○ |
| Topic | 明示指示どおりの採用・配信変更に伴う作成のみ | ○（適用された redeliver / replace 提案でも作られる） |

## 10. PII と入口拒否

Memory と同じ入口拒否（`redact.py`、commit hook と共用の禁止パターン。`docs/memory.md` 4 節）を Project State の全書き込みに適用する。本名・所属・学籍番号・secret・token・ホームディレクトリを含む絶対パス。検査ファイルが読めないときは「合格」ではなく「検査できなかった」と報告したうえで書き込みを通す（`unchecked` の印が結果に付く）。artifact の `locator` は参照なので、Memory 側の参照と同じくホームディレクトリを `~` に書き換えてから検査する。

## 11. 自動処理は決定的なもののみ

LLM background worker や、利用頻度・経過日数・confidence による自律的な Memory の採用や retire は置かない。実行できるのは、明示指示に従った操作、登録済み Temporary Context の期限失効、承認済み置換に伴う旧 Memory の retire までである。その他の存在する自動処理は lease の導出判定・token count・hard limit・重複照合・orphan reference check であり、決定的である。「この Task は終わったように見える」という LLM 判定はしない。

## 12. インターフェース

### 12.1 MCP Tool

Memory 関連 Tool は `docs/memory.md` 7.1 節に記す。`session_bootstrap` は Task card も返し（8 節）、`pain_report` は 9 節の二つの形を受けるため `prevention_kind`（`rule` 既定 / `work`）と `task_id` を取る。Project State 関連の Tool は次のとおり。

| Tool | 役割 |
|---|---|
| `task_create` | 重複照合つきの Task 作成（5.2 節） |
| `task_get` / `task_search` / `project_list` | 明示取得・検索 |
| `task_checkpoint` | Agent が state を書く唯一の Tool。Current State（phase を含む）の置換と任意の Task 名変更（楽観チェック・重複照合・hard limit・予算判定つき）+ ruling の記録・上書き・定着・取り下げ、artifact の追記。state のスナップショットは保存しない（5.6 節） |
| `task_propose_close` / `task_withdraw_close_proposal` | 終了の提案と取り下げ（6.1 節） |

有効な ruling は `task_get` が常に返し、artifact と close の checkpoint は `task_get` の展開引数として提供し、Tool 数の増殖を避ける。全文の state を返すのは `task_get` だけで、他の Task 系 Tool は card view と予算を返す（5.3 節）。**`task_close` は Agent 用 MCP に置かない。**提案は close ではないので `task_propose_close` はこの禁止に触れない。

### 12.2 CLI

```text
mashu                           人向け dashboard。Attention / Memories / Work / Settings を開く
mashu gui                       Task を含む一覧の読み取り専用ブラウザ表示（docs/memory.md 7.2 節）
mashu desktop-backend           デスクトップアプリの子プロセス。Task と Project の操作を Work と close の画面と同じ関数で行い、配信プレビューは記録を残さない（docs/memory.md 7.2 節）
mashu task list [--dormant] [--closed]
mashu task show <id>            state・履歴・artifacts を全文
mashu task create / touch <id>
mashu task close                決定の画面（引数なし）
mashu task close <id>... [--outcome ...] / reopen <id>

mashu pain --prevention-kind {rule,work} [--task <id>]   9 節の二つの形
```

dashboard は Attention / Memories / Work / Settings & health の四領域を持ち、各画面から戻るたびに件数を再集計する。Attention は review、close proposal、dormant Task を扱う。Work は active / dormant / closed Task と Project を閲覧・検索し、Current State、proposal、全履歴、artifact を表示する。User は Task の create / touch / close / reopen（デスクトップアプリでは休止も）に加え、open Task の名前・所属 Project・Current State と Project の名前を編集できる。編集入力は現在値を入力バッファへ入れて開き、全文の再入力ではなく既存値の部分修正として扱う。現在値を人が訂正する経路であり、ruling・checkpoint・artifact と過去の記録は編集しない。Settings & health は status、現在の cwd に対する bootstrap preview、Project と route の作成・編集・削除、配信量の上限、エージェントの承認のオンオフ、migration を扱う。

Work の `c` は選択中の Task だけを同じ close decision screen で開く。専用一覧、Work、CLI の `task close <id> --outcome ...` は、明示 outcome と proposal acceptance を別操作にする。proposal acceptance は画面に出した proposal と state を transaction 内で再照合する。stale 確認は proposal を受理するときだけで、reason の入力中に Ctrl+C を受けたら変更しない。

**Uramashu（裏摩周）** は、未完了の Task を Project と最終更新日で一覧する任意のツールである。点は各 Task の最後の更新を示す。Project のアイコンで一覧を、日付のセルでその日の分を開ける。

ソースは同じリポジトリに置く。実行ファイルは本体の wheel・デスクトップアプリ・自動更新には含めず、GitHub Releases の `uramashu.pyz` として配る。

**デスクトップアプリ**では、設定 → 一般の「インストール」で、実行中の Mashu と同じ版（beta を含む）の `uramashu.pyz` を取得する。取得先は `https://github.com/<owner>/<repo>/releases/download/v<version>/uramashu.pyz` で、`tools/update.sh` と同じく GitHub の origin があればそこを、なければ公式リポジトリを使う。取得中はほかの要求も待つ。ダウンロードは 8 MiB、約 30 秒を上限とする。手元にある `.pyz` は「ファイルから…」で選べる。

どちらの経路でも、アーカイブの `__main__.py`（256 KiB まで）と実行中の checkout の `uramashu/__main__.py` を改行を LF に揃えて照合する。完全一致した場合に限り、その内容を `~/.config/mashu/addons/uramashu.py` に原子的に保存する。照合できない場合や取得に失敗した場合は既存の導入を残す。「アンインストール」はこのファイルだけを消す。DB と手元の `.pyz` は変わらない。

導入済みで照合が通る間だけ、左のナビの「作業」と「設定」の間に Uramashu が現れる。導入と削除は再起動なしで反映する。起動時の確認は DB に接続せず、非対応の backend ではナビに出さない。更新で照合が通らなくなったら設定から再インストールできる。

デスクトップアプリではナビの右側全体に一覧を表示する。「進行中」「休止」の切り替えと検索で表示対象を絞り込める。各 Project の右に「以前」と直近 15 日分のセルを配置し、点の色と形で phase を示す。ウィンドウ幅が 860 px 以下の場合は Project 名の下にセルを配置する。

初期表示では全行を閉じておく。Project 名またはアイコンを選択すると全件、セルを選択すると該当する Task のみを、選択した行の直下に最終更新日順（降順）で表示する。別の行を開くと元の行は閉じる。同じ箇所の再選択または Esc で詳細を閉じる。「作業で開く」で該当する Task に移動する。

`uramashu.tasks` は `tasks.task_list(cur, activity="open")` を読み、導入した `_task` で整形して返す。読み出すたびに保存したコードを checkout と照合し、照合したバイト列だけを実行する。Task 情報をファイルには書かない。

**単独で使う場合**は Mashu の checkout で `uv run python /path/to/uramashu.pyz` と実行する。`db.read_only` で読むだけで、自己完結の HTML を書き出してブラウザで開く（`--out`、`--no-open`）。再実行すれば現在の state で作り直す。HTML は Task の内容をそのまま含む私的なデータなので、既定の書き出し先は `~/.cache/mashu/uramashu.html` で、POSIX では所有者だけが読める。

短縮 ID の解決は Memory 側と同じ規則（表示される先頭 8 文字、4 文字未満と多重一致は候補を挙げて拒否）を共用する。

### 12.3 配送

`session_bootstrap` の二段配送（SessionStart フック + フック無しクライアント向け 2 行 shim）は `docs/memory.md` 5.1 節に記す。task 系の規律（9 節の三行と、古い日付の state の裏取り）は server instructions が運ぶ。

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

```text
Task lifecycle:
  ruling は User の言葉なしに記録・上書き・取り下げされず、定着には正本参照が必須で、一つの ruling は最大一度しか終了しない
  task_get は有効な ruling をすべて User の言葉つきで返し、終了した ruling や過去の attempt と decision を返さない
  Agent は Task を close できない
  Agent の close proposal は Task の status を変えない
  沈黙は Task を close しない（lease は dormant 導出までしかしない）
  dormant な state は現在の真実として配信されない
  Task card は日付なしで配信されない
  Current State 全文は card だけでは配信されず、着手前に task_get する

Memory:
  Agent 独自の Memory change は pending proposal に留まる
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

## 15. 観測指標と、この設計が誤りだったと知る方法

event_log から最低限次を測れるようにする。active / dormant Task 数、自動 dormant 率、reactivate 頻度、Task card と full detail の token 使用量、`task_card_write_refused` の件数と超過量、`ruling_recorded`・`ruling_settled`・`ruling_superseded`・`ruling_withdrawn`・`ruling_cap_refused` の件数、checkpoint の打たれた率、stale-state incident（古い state を信じて誤った作業が出た pain_report）、有った知識が使われなかった incident（Task の state や ruling、または指示ファイルや skill にあったのに、それを使わずに誤った作業が出た pain_report。`ignored_task_id` か `ignored_source` を渡すと `knowledge_unused` として数える）。

| 観測 | 意味 |
|---|---|
| Task card が長文化する | goal / status が索引でなく日誌になっている。card 上限を較正する |
| `task_card_write_refused` が多い | card 上限が実際の書き方に対して狭いか、goal / status に詳細を書いている。内訳でどのフィールドが超過を生んだかを見る |
| full detail が長文化する | schema が広すぎるか、原典を Task に複製している。field 数・上限を見直す |
| active Task が増え続ける | lease が長すぎるか activity の定義が広すぎる |
| dormant から頻繁に reactivate される | lease が短すぎる（研究のリズムに合っていない） |
| User がほぼ close しない | dormant が機能していれば失敗ではない。close を lifecycle の必須条件と考えない |
| ruling の枠が数日で埋まる、`ruling_cap_refused` が多い | User の言葉という入口が効いていない。Agent が細かな指示まで ruling にしていないか見る |
| ruling の文を User が「そんなことは言っていない」と訂正する | 狭い許可を広げて書いている。言葉と並べる提示が効いていない |
| 「前に試した」「前に決めた」の出し直しが増える | 試行と Agent の判断を Mashu から外した判断が誤り。プロジェクトの文書やログから引けていない |
| プロジェクトの文書が同じ速さで同じ中身に膨らむ | 問題は置き場でなく書き手の動機にある |
| Agent が state を記録しない | instructions / hooks を改善する。記録漏れは誤情報の自動生成より安全 |
| stale-state incident が起きる | 日付つき提示と裏取り規律（3.1 節）が機能していない。配信形式を疑う |
| 有った知識が使われなかった incident が起きる | 知識は届く場所にあったが、判断の瞬間に効いていない。Task なら ruling の書き方か、別の Task にある裁定を辿れないことを、指示ファイルなら文面か届き方を疑う。Memory に「そこを読め」という規則を足しても直らない |
| Memory nomination が大量になる | Project State の情報を Memory へ安易に昇格させていないか疑う |
| 再開の拾い直しが減らない | Project State そのものの誤りを疑う。1 節の動機が反証されたことになる |

成功条件。新セッションで bootstrap card から継続対象を短時間で選び、`task_get` 1 回で現在地を復元できる。User が決めたことを出し直さない。Agent が長大な作業日誌を生成できない。User が close を忘れても古くなった card が push され続けない。そして作業状態が Memory の容量を圧迫しない。

## 16. 非目標と、持たない機構

Mashu は、chat history の全保存・AI 日記・Git / Obsidian / Issue tracker の置き換え・document management・vector knowledge base・自律的な project manager・完了の自動判定・universal semantic memory のいずれでもない。

speculative extraction・Session End Extraction・LLM sweeper・pgvector・unified Knowledge Entity・未審査知識の配信・まとめて行う Review・stale の自動書き換え・Agent の自律的な Memory の採用や retire・AI による Task 完了判定は持たない。明示指示に従う Memory 操作は `docs/memory.md` 4.1 節の provenance を伴う。

## 17. 中心命題

> **人間と Agent が毎回読むものは極小にする。大量に残すものは履歴として隔離する。恒久化するものには実証を要求する。そして現在の状態は、それが最後に確認された日付とともにしか語らせない。**

Memory は少なく、強く保つ。Agent 独自の案は pending とし、明示指示を受けた Agent の実行は出所を残すが、記録は認証ではない。Current State は Agent が頻繁に置換するが、常時配信するのは小さな日付つき card だけで、全文は既知の Task IDから必要時に読む。履歴は残すが配信しない。Artifacts は複製せず参照する。Task の完了は人が決め、進行中かどうかは活動の証拠が決める。

> **沈黙を完了と解釈しない。だが沈黙した Task を永遠に現在として配信もしない。**
