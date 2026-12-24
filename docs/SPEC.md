# SPEC — 完了の定義とユニット契約

エントロピー削減の仕組みの正本仕様。本書と、テスト係が本書のみから先行作成した受け入れテスト（`tests/`）が、実装の完了条件になる。

## 1. 前提

- 判定は3層：①コードで拾う（判断を入れない）→ ②専用の削減係が証拠つきで判定する → ③組織（削減係）が専用タブ「エントロピー候補」に仕分けを記録し、実行も組織側が行う。本人の確認は行わない。
- 置き場所は専用の定期タスク「エントロピー削減タスク」（週次実行＋大作業直後の臨時実行、履歴が残る形。詳細は §8）。
- 指標：行数・削減率は目標にしない。意味の保存率を絶対の制約とし、到達可能性100%を保つ。削減量・総量は結果として記録するだけ。
- 月次棚卸し＝検出と深い点検、本仕組み＝実行の一本窓口。棚卸しの検出結果は候補入力として受け取る。候補の提示先は専用タブ「エントロピー候補」に一本化する。
- 文章ルールのツール化（タスクフォース、Issue #30）もエントロピー削減の一形態として扱う（§9）。
- 疎結合：下記ユニットはそれぞれ独立した tool とし、単体でテスト・差し替え・再実行できる形にする。受け渡しは JSON ファイル（本書の交換形式）で行い、境界は contracts の検証で検査できる形にする。
- 費用は0円。処理はすべてローカルで完結し、外部送信はしない（提示先への書き込みは sheet-writer 経由のみ）。
- 埋め込みモデルは **cl-nagoya/ruri-v3-310m** とする。モデル名は設定 `embedding_model` で持ち、差し替え可能とする。detect の埋め込み経路は順位・相対評価を軸に候補を選ぶ（しきい値類はすべて設定値とする）。

## 2. ユニット構成と契約

パッケージ `entropy_reduction`。各ユニットは純粋関数 `process(payload, config)` を持ち、CLI は `python -m entropy_reduction.<unit> <input.json> <output.json>` の形で同じ処理をファイル入出力に接続する。終了コード：0=正常、1=交換形式の違反、2=設定の誤り。

| ユニット | 役割 | 入力 → 出力 |
|---|---|---|
| `config` | 設定の読み込みと検証 | 設定ファイル → Config |
| `contracts` | 交換形式の検証 | dict → 検証（違反は ValueError） |
| `linecount` | 行数計測（共通部品。棚卸し側からも呼べる） | テキスト／パス → 行数と種別 |
| `measure` | 第1層：総量の計測 | 対象一覧＋棚卸しラン状態＋実数 → snapshot |
| `detect` | 第1層：候補の機械抽出（判断を入れない） | snapshot＋棚卸し候補＋項目一覧 → candidates |
| `judge` | 第2層：証拠つき判定 | candidates＋証拠 → judged |
| `present` | 第3層：仕分け提示（提示行を作る唯一の経路） | judged → ledger_rows |
| `decisions` | 第3層：仕分けの読み取り（仕分け列 → execute の入力への変換） | 台帳行＋candidates＋judged → ledger_rows（execute の入力） |
| `execute` | 第3層：削減の実行（ガードつき） | 仕分けが記録された行（decisions の出力） → execution_record |
| `preservation` | 保存率テスト（合否の担保） | 確認問題セット＋回答結果＋項目の所在 → preservation_result |
| `remeasure` | 再計測と Before/After 報告 | before/after の snapshot＋preservation_result → remeasure_report |
| `contradictions` | 第1層：相反する記述の機械検出（判断を入れない） | documents（＋更新日・履歴のメタ情報） → contradictions（§10） |
| `resolve` | 第2層：相反の方向判定（証拠つき・本人判断なし） | contradictions＋方向の証拠 → resolutions（§10） |
| `fix` | 第3層：相反の書き換えと残存確認（ガードつき） | resolutions＋contradictions → fix_record（§10） |

配線層 `cycle` は §2 のユニットではなく、交換形式経由で各ユニットを接続し、実環境からの入力収集と運用状態を担う接続層である（§8）。

## 3. 交換形式（すべて `"kind"` と `"version": 1` を持つ）

### snapshot（measure の出力）
- `taken_at`：計測日（YYYY-MM-DD）
- `totals`：`repos` / `code_lines` / `md_lines` / `crons` / `hooks` / `custom_skills` / `ledger_open_rows` / `open_issues`（すべて整数。総量は推移の記録用で、評価の目標ではない）
- `sources`：入力の出所の一覧（例：`{"type": "harness_run", "run_id": ..., "candidates_by_state": {...}}`）

### candidates（detect の出力）
- `items[]`：`id` / `source`（`inventory` | `weekly` | `embedding`）/ `target` / `category`（`duplicate` | `dead` | `bloat` | `other`）/ `title` / `detail`
- **判定の欄（verdict 等）を含んではいけない**（第1層は判断を入れない）。

### judged（judge の出力）
- `items[]`：`candidate_id` / `status`（`judged` | `needs_check`）/ `evidence`（`last_used` / `references` / `impact`）/ `verdict`（`delete` | `merge` | `codify` | `keep`）/ `migration_target`（統合・符号化の移行先。削除・保持では null）/ `reason`
- **証拠3点（last_used・references・impact）がすべて揃っている候補だけが `judged` になれる**。1つでも欠ければ `needs_check` に分離し、`verdict` は null とする。

### ledger_rows（present の出力）
- `rows[]`：提示行の1行分（タスク／状態／止まってる理由・前提条件／前提の確認方法／期日・次回確認日／関連リンク／最終更新の7要素）
- 行にするのは、`judged`（verdict が delete／merge／codify）と `needs_check` の候補。verdict が `keep` の候補は「対象外」として行にせず、件数だけを出力の `excluded_count` に報告する。`needs_check` の行は前提条件の欄に「要確認（証拠不足）」と明記する。
- **提示の形**：present は候補を確度で3段に分けて提示する。削減係の精査は主に「要確認」の段を対象とする。
  - 「ほぼ確実」：証拠3点が揃った `judged` の候補。証拠を併記して提示する。
  - 「要確認」：`needs_check` の候補。上記の「要確認（証拠不足）」の明記がこれに当たる。
  - 「対象外」：判定の結果、削減の対象にならない候補（verdict が `keep`）。行にはせず、件数のみを報告する。
  - 「ほぼ確実」の段は種類（`category`）ごとに束ねて提示し、グループ単位でまとめて仕分けできる形にする（1件ずつの確認を強いない）。
  - 週次の提示は増分のみとし、提示済みの候補を繰り返し提示しない。

### execution_record（execute の出力）
- `executed_at` / `items[]`（`candidate_id` / `action` / `result`）/ `counts`
- 記録に残すのは件数・名称・日付などのメタ情報のみ。ファイルの内容などの実値は含めない（他の交換形式も同じ）。

### preservation_result（preservation の出力）
- `preservation_rate`：確認問題の固定セットへの正答割合（削減後の md だけで答えさせる）
- `reachability`：元のルール項目のうち、削減後も md 内またはコード内（符号化）から辿れる割合
- `pass`：`preservation_rate` が設定の合格ライン以上、かつ `reachability` が 1.0 のときだけ true
- 確認問題セットに事故・例外系（`category` が `accident` または `exception`）の問題が1件も含まれない場合はエラーとする。

### remeasure_report（remeasure の出力）
- `preservation_pass` / `reachability` / `reduced`（`code_lines`・`md_lines` の削減量。記録のみで目標ではない）/ `totals_trend`（before/after の totals）

## 4. 設定（config）

設定はコードに直書きせず、設定ファイル（`config.local.json`、git 管理外）から読む。雛形は `config.example.json`。
必須キー：`bloat_md_lines`（肥大とみなす md 行数の入口の目安）/ `unused_days`（死蔵とみなす未使用日数の入口の目安）/ `preservation_pass_line`（保存率テストの合格ライン）/ `harness_state_dir`（棚卸しランの状態ファイルの置き場所）/ `ledger_target`（提示先の sheet-writer target 名。現行値は `entropy-candidates`＝専用タブ「エントロピー候補」）。
しきい値は「候補として拾う入口の目安」であり、それだけで何も消えない（判定と仕分けを通る）。
埋め込み経路のキー（雛形 `config.example.json` に既定値を置く。ファイルに無くても他のユニットは動くが、**埋め込み経路を実行するときは全キーが必須**で、欠ければ ValueError とする。コード側のフォールバック既定値は持たない）：`embedding_model`（採用モデル名。既定は cl-nagoya/ruri-v3-310m）/ `embedding_pca_components`（圧縮する次元数）/ `embedding_top_k`（順位ベース選択で見る近傍の順位幅）/ `embedding_relative_margin`（各チャンクの平均類似度からどれだけ際立っていれば候補にするかの相対マージン）/ `embedding_min_similarity`（絶対値の足切り。これ単独で候補を決めない）/ `embedding_chunk_chars`（チャンク化の最大文字数）。
その他のキー：`decision_labels`（仕分け列の表示値と decision の対応表。既定は `削除` → `delete`／`統合` → `merge`／`符号化` → `codify`／`保持` → `keep`。§7.5）/ `execute_root`（ファイル実体の executor の操作対象の基点ディレクトリ。任意。§7.3）/ `execute_target_bases`（対象名→基点ディレクトリの対応表。対象パスの先頭セグメントが対応付けられていれば、その基点配下として解決する。任意。§7.3）/ `harness_config_path`（棚卸しの設定ファイルへのパス）と `cycle_state_dir`（運用状態の置き場所）（いずれも cycle を実行するとき必須。§8）。

## 5. 完了の定義（受け入れ条件）

全体：
- **D1 疎結合**：各ユニットは単体で実行でき、交換形式さえ守れば差し替えられる。他ユニットの内部実装に依存しない。
- **D2 実行ガード**：execute は、仕分け（`user_decision`）が記録された行だけを実行対象にする。仕分けは組織（削減係）が記録する。仕分けのない行が1件でも混ざれば、全体を拒否して何も実行しない。
- **D3 証拠の必須化**：judge は証拠3点が揃った候補だけを `judged` にし、それ以外は `needs_check` に分離する。
- **D4 記録の非実値化**：すべての交換形式・記録はメタ情報のみを持ち、ファイル内容・接続情報・個人情報の実値を含まない。
- **D5 入力統合（二重計測の禁止）**：measure は同じ対象を重ねて数えない（対象名で一意化する）。棚卸しランの状態ファイルを候補入力として読み取れる。
- **D6 設定値化**：しきい値と合格ラインは設定ファイルから読み、設定を変えれば判定の挙動が変わる。コードへの直書きはない。
- **D7 保存率テスト**：preservation は保存率と到達可能性を計算し、合格ラインと到達可能性100%で合否を出す。事故・例外系を含まない問題セットはエラーにする。
- **D8 再計測報告**：remeasure は「保存率（合否）／到達可能性／削減量（記録のみ）／総量の推移」の4点を含む報告を出す。
- **D9 提示の一本化**：候補の提示行にするのは present だけ。needs_check の行には「要確認」を明記する。
- **D10 再実行可能性**：同じ入力に対する各ユニットの出力は決定的（日付フィールドを除く）。

## 6. テストについて

- テスト係は本書のみから受け入れテストを先行作成する（実装は見ない）。正常系の要所と異常系の基本ケースを押さえる。
- 実装係はテストを書き換えずに通す。実装中に必要になった回帰テストの追加はよいが、仕様由来か実装都合かは検閲で判定する。
- 実装中に本書と実装のズレが見つかったら、テストは書き換えず、ズレは仕様判断として別件に上げる。

## 7. 詳細契約

### 7.1 config／contracts／linecount／measure

- **config**：`load_config(path)` は検証済みの dict を返す。必須キー欠落・型違い（bool は int／数値として扱わない）・範囲外は ValueError。壊れた JSON・非オブジェクト JSON も ValueError。ファイル不在は FileNotFoundError（OSError）のまま。余分なキーは許容する。
- **contracts**：全形式共通で kind 一致と version==1（int、bool 不可）を必須とする。D4 の禁止フィールド（content／file_content／raw_text／body／password／token／api_key／secret／private_key／connection_string／connection_info／personal_info／credential／credentials）は、トップレベル・ネストを問わずどこに現れても ValueError。candidates の各要素に verdict キーが存在するだけで（null でも）ValueError。judged では status=judged のとき証拠3点がすべて非 null であること（references の空リストは証拠として有効）、status=needs_check のとき verdict は null 必須であることを検査する。
- **linecount**：入力は `{"text": ..., "target": 名前}` または `{"path": パス}`、出力は `{"lines": int, "category": "md" | "code" | "other"}`。行数は論理行（Python の `splitlines` の意味論）。種別は拡張子で判定し、対応表は `linecount.py` の定数に一箇所だけ集約する。text も path も無ければ ValueError、存在しない path は FileNotFoundError（OSError）、読み込みは UTF-8。
- **measure**：入力は measure_input（`taken_at`／`targets`／`counts`）。targets は必須で、各要素は name 必須、code_lines／md_lines は int（bool 不可）・0以上。同名 target は最初の出現だけを数える（D5）。counts の5キーは欠けたら 0 とする。sources は設定 `harness_state_dir`（`~` 展開）内の `*.json` をファイル名順に読み、`{"type": "harness_run", "run_id": ..., "candidates_by_state": {...}}` を作る。状態ファイルに candidates_by_state が無く candidates（state 付きリスト）がある場合は state 別に数える。ディレクトリが無ければ sources は空、壊れた JSON の状態ファイルは ValueError。config は dict でもオブジェクト（属性）でも読める。
- **CLI**：設定の探し方は「環境変数 `ENTROPY_REDUCTION_CONFIG` → `./config.local.json`」。終了コードは 0=正常／1=交換形式の違反／2=設定の誤り。linecount は設定ファイルが無ければ空設定で続行する。

### 7.2 detect／judge

- **detect**：入力は detect_input（`snapshot`／`inventory_candidates`／`items`）。しきい値の境界は「以上（>=）」で適用する（肥大＝ md の `md_lines` が `bloat_md_lines` 以上、死蔵＝ `last_used_days_ago` が `unused_days` 以上）。`items` の同一 `signature` は重複候補を1件だけ出す。`inventory_candidates` は `source: inventory` でそのまま候補に載せ、category の不正は ValueError とする。候補 ID は中身（source／target／category／title、category が duplicate の候補は detail も）のハッシュから決定的に作る（D10）。連番にすると、前の週に残った行の仕分けが同じ番号の別候補に当たるため、使わない。
- **detect の埋め込み経路**：入力に `documents`（`target`／`text` の列）があれば、チャンク化 → 採用モデルでベクトル化 → 圧縮 → 類似ペア検出を行い、`source: embedding` の重複候補を出す。圧縮は**中心化しない truncated SVD**（データ行列の上位特異方向への射影）とする。候補の選択は順位・相対評価を軸とする：ペアが互いの近傍順位（設定 `embedding_top_k`）に入り、かつ類似度が双方の平均類似度＋相対マージン（設定 `embedding_relative_margin`）を超え、かつ絶対値の足切り（設定 `embedding_min_similarity`）以上であること。出力には本文の実値を含めず、類似度・順位などのメタ情報だけを載せる（D4）。`documents` が無い入力では埋め込み経路は動かない。
- **judge**：入力は judge_input（`candidates`／`evidence`）。証拠エントリは証拠3点に加えて判定案（`proposed_verdict`／`migration_target`／`reason`）を含む。証拠3点が1つでも欠ける、または判定案が欠ける候補は `needs_check` に分離する（verdict は null、不足点は reason に明記）。`proposed_verdict` が値域外なら ValueError。統合・符号化（merge／codify）で移行先が無い場合も ValueError。候補に無い ID への証拠は ValueError。入力の candidates が判定欄（verdict）を持てば contracts が ValueError とする（層の分離）。

### 7.3 present／execute

- **present の入力**：judged 形式そのもの。任意で次の補助フィールドを同梱できる（いずれも非実値の識別子・メタ情報のみ）。
  - `candidates`（candidates 形式）：候補の `target`／`category`／`title` を candidate_id で引くために使う。無くても行は作れる（その場合の行は candidate_id で識別し、束ねのグループ識別は付けない）。
  - `presented_candidate_ids`：過去の提示で既に行にした候補 ID の列。週次提示の増分管理に使い、該当候補は行にせず、出力の `already_presented_count` に件数だけを報告する。
  - `presented_on`（YYYY-MM-DD）：提示日。省略時は実行日。行の `updated_at` は提示日、`due_date`（次回確認日）は提示日の7日後とする。
- **present の段分けと行の組み立て**：`judged` かつ verdict が delete／merge／codify → 「ほぼ確実」。`needs_check` → 「要確認」。`judged` かつ verdict が `keep` → 「対象外」（行にせず `excluded_count` に数える）。行は7要素ちょうどで、`link` は candidate_id、`status` は「未着手」とする。「ほぼ確実」の行は証拠3点の要約（最終使用・参照・影響）と判定・移行先・理由を `reason` に併記し、種類（category）ごとの束ねとして `task` の先頭にグループ識別を付け、同種の行が隣り合うよう並べる。「要確認」の行は `reason` の先頭に「要確認（証拠不足）」を明記する。出力は ledger_rows 形式に `excluded_count`／`already_presented_count` を加えたものとする（contracts の検証は行の7要素と kind／version を見るため、これらの件数フィールドは検証と矛盾しない）。
- **提示先への実書き込み**：行の実シートへの追加は、呼び出し側（cycle／定期タスク）が sheet-writer 経由で行う（対象シートのローカル設定に従い、触る前に行配置を読み直す）。present ユニット自体は交換形式の生成までを担い、シートには触らない。
- **execute の入力とガード（D2 の具体化）**：入力は ledger_rows 形式で、各行は7要素に加えて `candidate_id`／`target`／`action`／`user_decision` を持つ（decisions の出力。台帳からの読み戻し時に付く）。ガードは fail-closed とする：行が0件、candidate_id の重複、`user_decision` の欠落・空白・値域外（delete／merge／codify／keep 以外）、`action` の欠落や `user_decision` との不一致、のいずれかがあれば、1件も実行せず全体を ValueError で拒否する。対象パスの解決先が `execute_root` 自体に一致する場合も「配下」ではないため全体を拒否する。present が出した直後の行（user_decision を持たない）はそのままでは実行できない。
- **execute の実行実体**：削減操作は executor（行を受け取り結果文字列を返す呼び出し可能オブジェクト）へ委譲し、`process(payload, config, executor=None)` で差し替え可能とする。executor が無い場合は、設定に `execute_root`（操作対象の基点ディレクトリ）があればファイル実体に対する executor を、無ければ記録のみの executor（実データに触らず `done` を返す）を使う。ファイル実体の executor の意味論：delete＝対象を削除、merge＝対象の内容を `migration_target` の末尾へ寄せてから対象を削除、codify＝移行（符号化）は組織側の開発で済んでいる前提で対象を削除。対象パスは基点配下に解決し、配下から外れるパス（絶対パス・`..` による脱出）は実行前に全体を拒否する。基点は2段で決める：対象パスの先頭セグメント（計測対象名）が設定 `execute_target_bases` に対応付けられていればその基点配下の残りパスとして、無ければ `execute_root` 配下として解決する。実書き換えの対象は git 管理下（追跡対象）のファイルに限る：実在する対象が追跡対象でなければ、その行は書き換えず `result` を `skipped_not_in_git` として記録し、他行の実行は続ける（merge は移行先が実在する場合、移行先も追跡対象であることが条件）。対象や移行先に、git に登録していない変更（`git add` 前の編集）があれば、消すと戻せないため書き換えず `skipped_uncommitted` として記録する。個別の操作失敗（対象不在など）はその行の `result` を `failed` として記録し、他行の実行は続ける。
- **execution_record の counts**：`total` は入力行数、`executed` は result が `done` の件数。verdict が `keep` の行は操作を行わず `result` を `kept` とし、`executed` には数えない。

### 7.4 preservation／remeasure

- **preservation の入力**：preservation_input（`questions`／`answers`／`item_locations`）。`questions` は各要素が `id`／`category`／`item_id` を持ち、`answers` は各要素が `question_id`／`correct` を持つ。`item_locations` は項目 ID → 所在リスト（`md`／`code`）の dict。payload が dict でない、`questions` が無い・空・リストでない、問題セットに `category` が `accident` または `exception` の問題が1件も無い（D7）、`item_locations` が無い・空・dict でない、`answers` が無い・空・リストでない、のいずれかは ValueError とする。
- **preservation の計算**：保存率は正答の answers 数 ÷ answers 総数。到達可能性の母集団は `questions` の `item_id` の和集合と `item_locations` のキーの和集合とし、所在リストが空でないリストの項目を到達可能とする（空リスト・欠落は到達不可。`code` のみでも到達可能＝符号化を数える）。`pass` は保存率が合格ライン以上、かつ到達可能性が 1.0 のときだけ true とする（境界は「以上」）。出力は preservation_result 形式ちょうどとし、返す前に contracts で検証する。
- **合格ライン（D6）**：合格ラインは設定 `preservation_pass_line` からのみ読み、欠落・数値でない・0〜1 の範囲外は ValueError とする（コードへの直書きフォールバックは持たない）。
- **確認問題セット**：確認問題セットは `tests/fixtures/preservation_questions_v1.json`（架空データ）とし、`accident`／`exception` カテゴリの問題を必ず含める。記録には識別子・カテゴリ・正答可否のみを持ち、問題文・回答文などの本文実値は入れない（D4）。
- **remeasure の入力と再利用**：remeasure_input（`before`／`after`／`preservation_result`）。いずれか欠ければ ValueError。`before`／`after` は contracts の snapshot 検証、`preservation_result` は contracts の preservation_result 検証を通し、違反はそのまま ValueError とする。削減量は数え直さず、検証済み snapshot の totals をそのまま使って before − after で算出する（measure と同じ物差しの再利用）。`totals_trend` には before／after の totals 全体のコピーを載せ、出力は remeasure_report 形式として返す前に contracts で検証する。

### 7.5 decisions（仕分けの読み取り）

- **形式定義**：仕分けは、専用タブ「エントロピー候補」の「仕分け」列（I列）の選択値（`削除`／`統合`／`符号化`／`保持`、未選択＝仕分けなし）とする。仕分けは組織（削減係）が判定に基づいて記録する。
- **decisions の入力**：payload は `rows`（提示先から読み戻した行の列。各行は7要素に加えて仕分け列の値 `decision_label` を持つ。ledger_rows 形式の dict そのものでもよい）／`candidates`（candidates 形式。`target` の解決用）／`judged`（judged 形式。`migration_target` の解決用）を持つ。各要素は contracts の検証（`validate_ledger_rows`／`validate_candidates`／`validate_judged`）を通す。対象行は `link` が candidates の `id` と一致する行だけとし、候補と無関係な一般行は無視する（出力にもスキップの件数にも入れない）。`decision_label` は contracts の禁止フィールドに当たらず、出力行には含めない。
- **判定規則**：`decision_label` の完全一致でのみ仕分けとして扱う（前後の空白も想定外）。空・欠落・None は `no_decision`、対応表にない値と文字列でない値は `unknown_decision` として、いずれも実行段へ進ませない（fail-closed）。
- **出力行**：仕分けが取れた行は、読み戻し行の7要素＋`candidate_id`（= `link`）＋`target`（candidate の target）＋`action`（= decision）＋`user_decision`（= decision）とし、decision が merge／codify の場合は judged 項目の `migration_target` を付ける。
- **スキップの記録**：候補行のうち出力に入らなかったものは、理由コードつきで出力の `skipped`（各要素は `candidate_id` と `reason_code` のみ。本文など実値は入れない＝D4。D4 の禁止フィールド名も使わない）と `skipped_count` に記録する。理由コードは `no_decision`／`unknown_decision`／`missing_migration_target` を区別する。
- **移行先欠落の扱い**：decision が merge／codify で移行先が取得できない場合（候補が `needs_check`、判定が delete／keep で移行先が無い、対応する judged 項目が無い等）は、その行を出力に入れず `missing_migration_target` でスキップとして記録する。移行先を捏造しない。
- **重複の扱い**：同一候補に仕分け済み行が複数ある場合は黙って間引かず両方を通す。重複を全体拒否するのは execute の D2 ガードの役割とする。
- **0件の扱い**：仕分け済み0件でも正常出力（ledger_rows 形式で `rows` は空）とする。実行段が空で拒否するのが fail-closed として正しい。
- **対応表の設定化と既定値（D6 との関係）**：対応表は設定キー `decision_labels` で丸ごと差し替え可能とする（存在する場合は空でない dict、キーは空でない文字列、値は `contracts.JUDGED_VERDICTS` のいずれか。不正は ValueError とし、`config` の読み込み時と `decisions` の実行時の両方で検証する）。設定に無い場合は `decisions` モジュール内の既定値（§4）を使う。この既定値は合格ラインのような判定値ではなく形式定義（表示値と decision の対応）であるため、D6 の「しきい値・合格ラインは設定から読み、コードへの直書きフォールバックを持たない」には当たらない。形式定義をコード側に一箇所だけ持つのは linecount の種別対応表と同じ扱いとする。
- **形式変更時の差し替え方法**：表示値や対応だけが変わる場合は、設定 `decision_labels` を差し替えるだけで済む。記入する列など形式そのものが変わる場合は、読み取りユニット `decisions` を差し替える（入力の `rows`／`candidates`／`judged` と出力の ledger_rows 形式は変えないため、execute 以降は無変更で接続できる）。
- **実行済みの判別**：実行した候補行は、呼び出し側（cron の担当）が専用タブの状態列（C列）に「実行済み」と書き戻し、読み取り時は状態が「実行済み」の行を decisions の入力から除外する。実行済み行の二重実行はこの判別で防ぐ。

## 8. 配線と運用（cycle／定期タスク／仕分け）

- **配線層 cycle**：一巡（measure → detect → judge → present → 提示先への行追加 → complete）は配線層 `cycle` が担う。judge の証拠集め（第2層）は実行するエージェント（削減係）が担い、cycle は judge の前後（candidates の生成と、judged から提示への変換）を接続する。一巡の流れ自体は日付・実環境に依存するため決定的ではない（D10 は各ユニットに対する要求で、cycle はその対象外）。
- **cycle の設定キー**：`harness_config_path`（棚卸しの設定ファイルへのパス）と `cycle_state_dir`（運用状態の置き場所）を追加で必須とし、欠落・不正は設定エラー（終了コード 2）とする。コード側のフォールバック既定値は持たない（D6 と同じ）。
- **対象範囲**：対象の列挙は inventory-harness の設定（`harness_config_path` が指す config.json の `targets.mirrors_dir`／`extra_targets`／`exclude`）を正とし、二重定義しない。現行の列挙は github-mirrors 配下の git リポジトリ群＋custom-skills（deadline-ledger を除く）。走査では `.git`／`__pycache__`／`node_modules`／`.venv`／`.pytest_cache`／`.mypy_cache` を枝刈りする。項目（item）の最終利用日は、git リポジトリでは対象ファイルの最終コミット時刻、取得できない場合と git でない対象ではファイルの更新時刻（mtime）とする。
- **counts の供給**：measure の counts（crons／hooks／custom_skills／ledger_open_rows／open_issues）は、実行するエージェントが環境（cron 一覧・hook 一覧・台帳・GitHub）から集め、5キーちょうどの JSON ファイルで prepare に渡す。欠落・余分・非整数・負数は ValueError とする。
- **棚卸し候補の入力統合**：棚卸しランの候補のうち終端状態（reported／rejected_as_spec）でないものを detect の inventory_candidates として取り込む。分類の対応は viewpoint の skill-md-bloat → bloat、md-redundancy → duplicate、それ以外 → other とし、（target, title）の重複は最初の1件だけを残す。
- **指標の定義**：週次サイクルの報告（cycle_report）に、到達可能性・重複率・死蔵率・総量の推移を並べる（§3 の remeasure_report には含めない）。死蔵率は「source が weekly で category が dead の候補数 ÷ 走査項目数（items の件数）」。重複率は「signature を2件以上で共有するグループに属する項目と、埋め込み経路の重複候補の target との和集合の件数 ÷ 走査項目数」。走査項目数が 0 のとき両率は null とする。率は小数第4位までに丸める。到達可能性は直近の保存率テスト結果（状態ファイル last_preservation）があればその reachability を載せ、無ければ null とし、報告では「未計測」と明記する。総量の推移は、前回の snapshot の totals を before、当回の totals を after とする（初回は before が null）。
- **増分の安定キー**：候補 ID は detail の変化などで変わりうるため、提示済みの管理は安定キー（source|target|category|title）で行い、assemble-present で当該ランの候補 ID に変換して present の `presented_candidate_ids` へ渡す。提示済みの記録には、行になった候補（needs_check の行を含む。verdict が keep の候補は行にならないため記録しない）を残す。既知の制約として、同じ target に対する複数の埋め込み重複候補（相手先が異なるペア）は同じ安定キーに集約されるため、後続の週で新しいペアが出ても提示済みとして抑制されうる。候補の交換形式には相手先を表す構造化フィールドが無いための制約で、抑制側に倒す判断とする（月次棚卸しの深い点検が受け皿になる）。
- **提示先への提示順**：assemble-present が出す ledger_rows は、束ねグループ間の並びを候補（candidates）の初出順とし、グループ内の行順は present の並びのまま、「要確認」の行は末尾に置く。present の束ね（同種の行の隣接）は保たれる。この整えは cycle 側で行い、present 本体は変更しない。
- **complete の前提**：提示先への行追加は呼び出し側（cron のエージェント）が sheet-writer 経由で行い、complete は workdir の append_result.json（追加した行数）が ledger_rows の行数と一致することを確認してから提示済み状態と履歴を更新する（一致しなければ ValueError とし、状態は更新しない）。complete の run_date と指標は prepare_summary.json から読む。
- **運用状態の置き場所**：`cycle_state_dir` 配下に presented.json（提示済み）／snapshots（回ごとの snapshot）／history.jsonl（回の履歴）／runs/<日付>（回ごとの作業ファイル）を置く。detect_input は文書本文（実値）を含むため保存しない（D4）。
- **定期タスク**：cron `entropy-reduction-weekly`（金曜 10:08、owner は goal:ai-organization、配信先はAI組織チャット）。大作業直後の臨時実行は同ジョブの手動実行で行い、自動検知はしない。
- **仕分けの記録**：仕分けは週次実行の中で組織（削減係）が行い、専用タブの「仕分け」列に記録する。シート監視 hook `entropy-sort-sheet-watch` は無効化済みで、仕分け完了の検知は行わない。
- **実行の安全側の担保**：実行対象は「仕分け」列に仕分けが記録された行だけに decisions が限定する（fail-closed）。削減の実行は保存率テストの合格を条件とする。週次 cron（金曜10:08）が提示→仕分け→実行→再計測の一巡を担い、実行済み行の二重実行は状態列「実行済み」の判別で防ぐ（§7.5）。

## 9. 関連する取り組み：ルールのツール化（タスクフォース）

- **位置づけ**：AIエージェント改善タスクフォース（Issue #30）が行う「文章ルールのツール化」も、エントロピー削減の一形態とする。文章ルールをツールへ移すことで、md 側の記述量が減り、解釈のばらつき（読み手による解釈差）も減る。ツール化に伴い、md 側は「ツールへの参照＋要点」だけを残す形に痩せさせる。
- **本仕組みとの分担**：本仕組みは文書そのものの削減（削除／統合／符号化／保持の仕分けと実行）の一本窓口であり、ツール化の実作業はタスクフォース側の開発フローが担う。本仕組みの仕分けで「符号化」とされた候補はタスクフォースへ渡す（境界ルール）。execute における符号化の意味論（移行は組織側の開発で済んでいる前提で対象を削除する。§7.3）は、この分担に基づく。
- **制約の共通化**：ツール化でも意味の保存が絶対の制約であり、保存率テストの到達可能性では「コード内から辿れる」ことも到達可能に数える（§7.4）。ツール化できない部分は md に残す。
- **目的は正確性の担保**：ツール化の目的は文字量の削減ではなく、md ファイルの正確性の担保である。意味の保存を絶対の制約とし、正しさのために増える分は増えてよい。削減量は結果として記録するだけであり、目標にしない。
- **実績**：2026-11-14、タスクフォースの初回走査分のケースが完了した。ツール化・書き換えのケース36件（Issue #31〜#33、#35〜#67。いずれも完了・クローズ済み）に加え、ルール間の相反の解消1件（#34）を実施し、対象 md が「ツールへの参照＋要点」に痩せた。
- **週次実行**：2026-11-17、週次第1回を実行した。抽出21件・起票16件（Issue #70〜#85。ツール化13件＝#70〜#82、書き換え3件＝#83〜#85）・確認待ち4件・繰り越し0件。1件は既存 Issue #58（ig-plan「When to post」）へリンクし新規起票せず、秘匿チェックは全件ヒットなし。

## 10. 相反する記述の検出と修正（Issue #1）

実行系の文書（md）に残る相反する記述を、エントロピー削減の流れの中で検出し、本人の判断なしに正しい形へそろえる。別システムは新設せず、§2 の3層（機械抽出→証拠つき判定→ガードつき実行）に新しいユニットを足す形で組み込む。保存率テストは相反解消の最終判断に使わない（§10.4）。

### 10.1 検出（contradictions、第1層・判断を入れない）

- **入力**：`documents`（`target`／`text` の列。detect の入力と同じ形）。各 document は任意で `modified_days_ago`（最終更新からの日数）と `removed_literals`（そのファイルの履歴で削除された主張リテラルの列）を持てる。配線層（cycle）が git から供給する。
- **文と主張の抽出**：文書を見出しで節に分け、コードフェンス内を除く各行を「文」とする。文から主張（claim）を機械抽出する。主張の形は2種：数値主張（`最大`／`上限` 等の接頭辞を伴いうる「数値＋単位」。単位は 件／回／人／名／日／週間／時間／分／秒／%／円／行／文字）と、無制限主張（「絞らない」「制限なし」「上限なし」等の句）。主張リテラル（例：`最大3件`）は主張を示す最小の句とし、交換形式に載せてよいメタ情報とする（文そのものは載せない）。
- **分母（per）**：数値主張は「1日あたり3回」のような分母（対象期間）を持ちうる。文に「数値＋期間単位（日／週間／時間／分／秒）＋あたり／当たり」の句があり、その後に数値主張が続く場合、その数値主張は分母つきとする。主張は `per`（`value`＝分母の数値、`unit`＝期間単位。分母が無ければ null。無制限主張では null）を持ち、主張リテラルは分母の句も含む（例：`1日あたり3回`、`1日あたり最大3件`）。交換形式の主張で `per` が欠落している場合は null とみなす（旧形式の互換）。
- **単位換算の正規化**：時間単位（秒／分／時間／日／週間）は秒へ換算して主張の同一性と相反の判定を行う。換算係数（秒＝1／分＝60／時間＝3600／日＝86400／週間＝604800）は `contradictions` モジュール内の換算表に一箇所だけ集約する。主張キー（同一性の判定子）は、数値主張では「次元（時間単位なら `time`、それ以外は単位そのもの）・秒換算した値・秒換算した分母（無ければ null）」とし、分母も同じ換算で正規化する。したがって「60秒」と「1分」は同一の主張（相反にならず支持も合算される）であり、「3分」と「60秒」、「1日あたり3回」と「1時間あたり3回」は相反になる。交換形式に載せる主張の `value`／`unit`／`per` は文書に書かれた元の表記のままとし、正規化はキー計算の中だけで行う。
- **ペア選択**：主張を持つ文だけを埋め込み経路（§7.2 と同じ設定キー・順位と相対評価の方式）でベクトル化し、類似ペアを選ぶ。ペアの2文の主張が食い違う場合に相反とする：数値主張同士で次元が同じで主張キーが異なる（値または分母が食い違う）、または数値主張と無制限主張の組み合わせ。主張キーが一致するペア・主張を持たない文は相反にしない。
- **3種の分類**（`type`）：同一文書・同一節内 → `within_section`。それ以外で、履歴の証拠（片側の主張リテラルが他方のファイルの `removed_literals` に含まれる）がある、または支持数で勝る側が2件以上あり負ける側の文書が勝る側の最新文書より古い → `leftover`（修正の残り物）。それ以外 → `cross_section`。
- **支持数**：各相反について、コーパス全体の主張つき文の中で各側の主張キーと一致する文の件数を `support`（`a`／`b`）として数える。`leftover` 分類の材料であり、方向判定（§10.2）には使わない（Issue #2 で多数決を廃止）。
- **却下済みペアの抑制（ホワイトリスト）**：入力は任意で `suppressed_pairs`（各要素は `a`／`b` の主張を持つ dict。順序は不問）を持てる。過去に escalate され、本人が「相反ではない」（条件・スコープ違い等）と判断したペアを呼び出し側が記録し、次回以降の検出で混ぜないための機構である。検出された相反の2側の主張キーの組が `suppressed_pairs` のいずれかと一致する場合、その相反は `items` に入れず、出力の `suppressed_count` に件数だけを数える。不正な形の `suppressed_pairs` は ValueError とする。
- **出力（contradictions）**：`items[]` は `id`（contra-1, …の決定的な連番）／`type`／`sides`（ちょうど2要素。各要素は `target`／`section`（見出しパス）／`line`（1始まりの行番号）／`claim`（`form`＝`value`|`no_limit`、`value`＝数値または null、`unit`＝単位または null、`literal`、`per`＝分母（`value`／`unit`）または null））／`similarity`／`support`／`modified_days_ago`（`a`／`b` それぞれの文書の最終更新からの日数。不明なら null）／`related`（同じ主張キーを持ち、かつその側の代表文との類似度が足切り（`embedding_min_similarity`）以上の関連文の列。各要素は `target`／`line`／`side`＝`a`|`b`。話題の違う同値の文を巻き込まないための類似度ゲートであり、§10.3 の一括そろえに使う）。出力は `suppressed_count`（抑制した件数。0 の場合も含め常に出力する）をトップレベルに持つ。判定の欄（winner 等）を含んではいけない（第1層は判断を入れない）。
- 埋め込み経路の設定キーは §4 の埋め込みキーと共通とし、実行時に欠ければ ValueError とする（detect と同じ）。

### 10.2 方向判定（resolve、第2層・本人判断なし）

- **入力**：`contradictions` と、方向の証拠。`conversation_records`（本人の過去の会話・発言の記録。各要素は `date` と `claim`（形・値・単位・分母）を持ち、主張キーが一致する側を支持する）と `runtime_facts`（実行側の実態。各要素は `claim` を持ち、主張キーが一致する側を支持する。任意で `date`（その実態が確認・変更された日）を持てる）。主張の一致は §10.1 の主張キー（単位換算・分母の正規化込み）で判定する。証拠の収集は実行するエージェント（削減係）が担う。
- **判定の優先順位**（Issue #1 の要件2 を Issue #2 で改訂）：①**時間軸つきの実態優先**：`date` を持つ `runtime_facts` があり、その最新日付が、両側のいずれかを支持する `conversation_records` の最新日付より新しい場合、その最新日付の実態だけで一意に決まれば `runtime` で決める（発言より後に実態が変わった形跡がある場合は、古い発言で実態を否定しない）。②本人の過去の会話・発言（`conversation`）。支持する記録が両側にあれば最新の日付の記録で決める。同日の記録が両側を支持する場合はこの段では決めない。③実行側の実態（`runtime`、日付の有無を問わず全ての実態で一意に決まる場合）。④修正の新旧（`recency`）**だけ**で決まるケースは自動修正の根拠にせず、`escalate` とする（新旧は決定的な証拠ではないため）。**支持数による多数決（整合）は使わない**（Issue #2 で廃止：片側だけ更新されて他が古いままの場合に多数決が先祖返りを起こすため）。**上のどれでも決められない場合だけ `escalate` とし、本人の判断に上げる**（確認事項チャット行きは呼び出し側のエージェントが担う）。
- **出力（resolutions）**：`items[]` は `contradiction_id`／`status`（`decided`|`escalate`）／`winner`（`a`|`b`。escalate では null）／`basis`（`conversation`|`runtime`。escalate では null）／`reason`。decided では winner と basis が必須、escalate では両方 null でなければならない（needs_check と同じ fail-closed の形）。なお交換形式（contracts）の入力としては、過去の記録との互換のため旧 basis（`consistency`／`recency`）も受理する。resolve が新規に生成するのは `conversation`／`runtime` のみであり、fix はそれ以外の basis を自動修正の根拠として扱わない（§10.3 の自動修正の対象）。

### 10.3 書き換えと残存確認（fix、第3層・ガードつき）

- **入力**：`resolutions` と `contradictions`。対象ファイルの実体は、設定 `execute_root`／`execute_target_bases` による2段の基点解決（§7.3 と同じ）でディスクから読む。基点の配下から外れる対象があれば、実行前に全体を ValueError で拒否する（fail-closed）。resolutions に対象の相反への判定が無い・重複する場合も ValueError とし、何も書き換えない。
- **自動修正の対象（Issue #2 で厳格化）**：decided な相反のうち、`basis` が `conversation` または `runtime`（機械検証できる確定的な根拠があるもの）だけを自動修正の対象とする。それ以外の basis の decided は書き換えず `escalated` として記録する（fix 側でも fail-closed に担保する）。
- **解消の基本形は削除（Issue #2）**：自動修正の対象について、負け側の文の行（主対象と、`related` のうち負け側の主張を持つ関連文）を**削除**して統一する。同じ指示を複数箇所に残すとエントロピーが上がるため、勝ち側の文への置き換えは基本形にしない。ただし削除は、次の4層ガードを削除対象の全行について満たす場合に限る。
  - ①**存在保証**：削除後も勝ち側の主張がコーパス内に主張として残ること。担保の形は、勝ち側の文の行が現ファイルにあり主張キーが検出時と一致することを削除前に確認し、かつ勝ち側の行が削除対象に含まれないこと（削除対象は負け側の主張キーと一致する行に限られるため、削除後も勝ち側の主張は元のファイルに残る）。
  - ②**単一主張**：削除する各行に含まれる主張が負け側の主張ただ1つであること（主張リテラルを取り除いた残りから別の主張が抽出されないこと）。
  - ③**文脈・参照の独立性**：削除する各行が、Markdown リンク（`](` で始まるリンク・参照形式リンク）を含まないこと。かつ箇条書きの項目であるか、前後の行が空行・見出し・コードフェンス・ファイル境界である独立した段落行であること（削除で段落が結合したり文の続きが切れたりしないこと）。
  - ④**Markdown 構造の整合性**：削除する各行が表の行（`|` を含む）でも番号つきリストの項目（削除で採番がずれる）でもないこと。節や文書が空になること自体は構造の破壊とはみなさない（正しいルールは勝ち側の文書に残る）。
- **部分置換へのフォールバック**：4層ガードのいずれかを満たさない場合は、削除ではなく、負け側の各行の**主張リテラル（数値＋単位＋分母の句）だけ**を勝ち側の主張リテラルへ置き換える（文の他の部分には触れない）。部分置換は勝ち側・負け側の双方が数値主張の場合に限る（無制限主張の句を数値リテラルと入れ替えると文が壊れるため。勝ち側または負け側が無制限主張で削除ガードを満たさない場合は部分置換を行わず `escalated` とする）。部分置換のリテラルは各行から抽出した主張リテラルそのもので特定する（主張キーの一致を確認済みの行では常に特定できる）。行の主張キーが負け側と一致しない場合は部分置換以前の問題として、位置の特定の失敗（次項）により `failed` とする（1件の相反については削除・部分置換・escalate・failed のいずれか一つの結果とし、中途半端な編集はしない）。
- **位置の特定と行ずれ**：編集位置は検出時の行番号と主張で特定する：各行について、行から抽出した主張キーが負け側の主張キーと一致することを確認する（関連文のリテラル表記は代表文と異なりうるため、主張キーで確認する）。同一ラン内の削除で後続の行番号がずれる場合は、同じファイルで先に削除した行数だけ記録行番号を補正してから確認する。補正後の位置でも主張キーが一致しなければ（検出後にファイルが変わった等）その相反は `failed` とし、推測で書き換えない。
- **git ガード**：実書き換えの対象は git 管理下（追跡対象）のファイルに限る（§7.3 の execute と同じ）。書き換え対象ファイルのいずれかが追跡対象でなければ、その相反は書き換えず `skipped_not_in_git` として記録し、他の相反の実行は続ける。git に登録していない変更があれば `skipped_uncommitted` とする。escalate の相反は書き換えず `escalated` として記録する。
- **リポジトリ境界ガード**：自動修正は同一リポジトリ（対象パスの先頭セグメント＝走査対象）の中に限る。関係ファイル（両側の文と `related`）が別リポジトリにまたがる相反は、decided であっても自動修正せず `escalated` として記録し、本人行きにする。別リポジトリ同士では正当に異なるルール同士を相反と誤検出して潰す危険があるためであり、適用範囲の同一性の本格的な判定は入れない（将来の判断事項）。
- **残存確認**：書き換え後に対象コーパス（入力に現れた全ファイルの更新後の内容）を再検索し、負け側の主張が残っていないことを相反ごとに確認する。残存の判定はリテラルの部分文字列ではなく主張として抽出できる形で行う（各行から主張を抽出し、負け側の主張キーと一致する行を数える。勝ち側の文の中に文字列として含まれるだけの出現は残存と数えない）。埋め込み設定が揃っていれば contradictions の再検出も併せて行い、負け側の主張を含む再検出はその相反の残存に加える。結果は `residual_check`（`performed`／`remaining`＝全相反の残存の合計）に記録し、残存がある相反だけ result を `failed` とする。
- **出力（fix_record）**：`fixed_at`／`items[]`（`contradiction_id`／`target`（負け側の主対象）／`result`＝`fixed`|`escalated`|`skipped_not_in_git`|`skipped_uncommitted`|`failed`／`method`＝`delete`|`partial_replace`|null。`fixed` のとき必須、それ以外では null）／`counts`（`total`／`fixed`）／`residual_check`／`requires_preservation_refresh`（書き換えが1件でもあれば true。§10.4）。記録にはメタ情報のみを持ち、文の実値は含めない（D4）。

### 10.4 保存率テストとの関係

- 相反解消の最終判断は §10.2 の方向判定であり、保存率テスト（preservation）の合否を書き換えの条件にしない。誤った側の記述は保存対象ではないためである。
- 書き換えを行った場合、保存率テストの確認問題セットは修正後の正しい状態に合わせて更新する側とする。fix は `requires_preservation_refresh` でその必要を記録し、問題セットの更新は呼び出し側（削減係）が行う。

### 10.5 配線（cycle）

- cycle にサブコマンド `scan-contradictions` を追加する。対象列挙と走査は prepare と同じ経路を使い、各 md 文書に `modified_days_ago`（走査項目の最終利用日数）と `removed_literals`（git 履歴で削除された行から抽出した主張リテラル。走査は直近20コミット分までとし、履歴が無い対象では空）を付けて contradictions を実行し、作業ディレクトリに `contradictions.json` と要約（件数と種別内訳）を出す。
- **却下済みペアの受け渡し**：`cycle_state_dir/contradiction_suppressions.json`（`suppressed_pairs` の列そのものの JSON）があれば、`scan-contradictions` はそれを読み、contradictions の入力に `suppressed_pairs` として渡す。ファイルが無ければ抑制なしとする。壊れた JSON や列でない内容は ValueError とする（fail-closed）。要約には `suppressed_count`（抑制した件数）を含める。抑制ペアの記録（escalate されたペアへの本人の判断の反映）は呼び出し側のエージェントが担う。
- resolve の証拠集めと fix の実行は、judge と同様に実行するエージェント（削減係）が CLI 経由で担う。書き換え後の差分確認も削減係の責務とする（fix は文単位の置換までを機械的に行う）。
- contradictions.json は主張リテラルを含むため、detect_input と同様に運用状態の作業ディレクトリ内だけに置き、リポジトリや提示先へは出さない。

### 10.6 完了の定義（本機能の受け入れ条件）

- C1：3種（within_section／cross_section／leftover）の相反を、実例（組織設計書の3件ルールのような実在の相反）で検出できる。
- C2：検出→方向判定→書き換え→残存確認が、本人の判断なしに一連で動く。決められない相反だけが escalate になる。
- C3：修正後に同一ルールへの言及が全て一致していることを、残存確認（再検索と再検出）で確認できる。
- C4：既存ユニットの交換形式・ガード（D1〜D10）は壊さない。新形式は contracts で検証でき、D4 の禁止フィールドを含まない。
- C5（Issue #2・分母と単位換算）：分母つき主張（「1日あたり3回」）を抽出でき、分母の違う同値の主張同士（「1日あたり3回」と「1時間あたり3回」）を相反として検出できる。時間単位は秒へ正規化され、「60秒」と「1分」は相反にならず、「3分」と「60秒」は相反になる。
- C6（Issue #2・方向判定）：方向判定に支持数の多数決を使わない。発言・実態の証拠が無ければ、支持数が偏っていても新旧のみでは決めず escalate になる。発言より新しい日付の実態が片側を支持する場合は、発言より実態が優先される。
- C7（Issue #2・削除と部分置換）：解消の基本形は削除であり、4層ガード（存在保証／単一主張／文脈・参照の独立性／Markdown 構造）を全て満たす場合にだけ削除される。ガードを満たさない場合は主張リテラルだけの部分置換に落ち、それもできない場合は escalate になる。fix_record の各項目に `method` が記録される。
- C8（Issue #2・自動修正の厳格化）：自動修正されるのは `basis` が `conversation`／`runtime` の decided だけであり、それ以外の decided は fix でも `escalated` になる。
- C9（Issue #2・ホワイトリスト）：`suppressed_pairs` に登録されたペアは再検出されず、`suppressed_count` に数えられる。cycle の `scan-contradictions` は `contradiction_suppressions.json` から抑制ペアを受け渡せる。
