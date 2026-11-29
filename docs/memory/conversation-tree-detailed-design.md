# COS Memory 会話木と知識DB 詳細設計書

> **置き換え**：2026-11-29 `docs/orchestrator/memory-v2.md`（COS-014）が本書を置き換える 本書は経緯として残す
>
> **版**：v0.4（AIDD-076：SessionStart 対応記録と Orca title による認定済み JSONL 取込を追加）
> **更新日**：2026-11-27
> **上位文書**：`docs/memory/conversation-tree-basic-design.md`（v0.1）→ `docs/memory/conversation-tree-requirements.md`（v0.2）、`docs/memory/detailed-design-v1.0.md`（§5.1・§6・§7.3・§8.1・§10.7・§11 を前提とする）
> **決定区分**：本書は設計提案。オーナーの決定は次の3つだけ
> - CT-GAP-04 は A（会話木1本・読むのは管理役だけ）
> - 短い発言（512 バイト以下の目安）は葉の1行に同じ文を残す（A 2026-11-25 オーナー「A」）
> - 参照切れは「元の発言なし」と表示する（CT-GAP-03 の推奨案で進行 異論なし）
>
> 数値の出典は3種類。**作者の設計値**（OptChat の値 COS では未検証）・**既存**（既存の設定・コード）・**提案値**（本書の案 設定で変更でき、計測前は確定しない）。

## 0. 読み方

- 本書は SQL・閾値・関数・CLI の引数を決める。構成と境界は基本設計（CT-BD-01〜08）に従う
- 既存の `sessions`・`events`・`digests` と `agent_kind` の CHECK は変えない。会話木は新しい表だけで持つ
- OptChat・pi-optchat のプロンプト・コードはコピーしない。参考の版（要件 §8）→ 抽象仕様（本書）→ 独自実装・テストの順で記録を残す。要約の指示文は実装時に独自に書く
- 「要検証」は実機・実データで確認するまで確定仕様として扱わない

## CT-DD-01 保存形式

**会話原文を持たず、位置・1行・型付き参照・project の集合だけを新しい表に持つ（CT-BD-01・CT-BD-02・CT-BD-04）**

### 表（schema 9）

| 表 | 役割 | 主キー・制約 |
| --- | --- | --- |
| `ct_conversations` | 会話1本。v0.1 は `conv_id='main'` の1行だけ | PK `conv_id` |
| `ct_sources` | 入力元。`source_key`（`hdb:` + 入力 DB の実パスの sha256 先頭16文字 DB を移したときの扱いは CT-DD-02「入力元の移動」）・`kind`（`hermes`） | PK `source_key`、`kind` の CHECK |
| `ct_watermarks` | 入力元ごとの読み取り位置（`last_rowid`・`fingerprint`・`updated_at`）。最適化であり、冪等性は `ct_items` の UNIQUE で守る | PK `source_key` |
| `ct_items` | 連番。位置と最小の属性だけを持ち、本文は持たない | PK (`conv_id`,`seq`)、UNIQUE (`source_key`,`session_id`,`message_uid`,`part`)、`role` は `user`・`assistant`・`delegate`・`return`、`late` は 0/1、`seq` は 0 始まり |
| `ct_nodes` | 木のノード。`node(level,idx)` が連番 `[idx·2^level, (idx+1)·2^level)` を覆う | PK (`conv_id`,`level`,`idx`)、`kind` は `verbatim`・`summary`・`concat`・`omitted` |
| `ct_refs` | 葉（`seq`）の型付き参照 | PK (`conv_id`,`seq`,`ordinal`)、INDEX (`ref_type`,`ref_id`,`version`)、`ref_type` は `knowledge`・`task`・`log` |
| `ct_projects`・`ct_project_members` | ノードの project の集合（規則の版つき） | PK (`conv_id`,`level`,`idx`,`rule_version`)（members は `project_id` を加える） |
| `ct_work` | 未生成ノードの作業キュー。完了した行は削除する（更新・削除する表は `ct_work` と `ct_watermarks` だけ） | PK (`conv_id`,`level`,`idx`)、`state` は `ready`・`retry_wait`・`failed` |
| `ct_views`・`ct_view_entries` | 保存した view と、その区間の並び | PK `view_id`／(`view_id`,`ord`) |

主な列

- `ct_items`：`occurred_at`（原ログの時刻）・`appended_at`（取込時刻）・`content_hash`（秘匿化後の本文の sha256）・`byte_len`（秘匿化後の本文の UTF-8 バイト数）・`part`（`body`・`call:<n>`・`result:<n>`。1つの Hermes のメッセージから発言1件と委任・返却を取り出すための枝番）・`late`
- `ct_nodes`：`line`（1行）・`line_bytes`・`reason`（`omitted` のとき `source_gone`・`source_changed`・`redaction_overflow`）・`provider`・`model`・`effort`（`summary` のとき既存の `knowledge_origins` と同じ項目）・`created_at`
- `ct_refs`：`ref_id`・`version`・`range_start`・`range_end`・`ident`。知識は ID と版、タスクは ID、`log` は `source_id`・世代（`version`）・バイト範囲に対応する。`ident` は参照切れの判別に使う識別情報（`log` は世代の `head_hash`、知識は版の `created_at`）
- `ct_projects`：`state` は `unknown`（未判定）・`none`（判定済みで該当なし）・`set`（1件以上）。`unknown` と `none` は別の値として保存する

### 不変条件

- ノードは一度作ったら書き換えない。`ct_nodes` に BEFORE UPDATE・BEFORE DELETE のトリガー（`RAISE(ABORT)`）を置く。未生成の状態は `ct_nodes` に行を作らず `ct_work` で持つ
- 後から変わる情報（project の判定・参照）はノードに入れず、追記専用の別表（`ct_projects` は `rule_version` ごとに追記、`ct_refs` は追記のみ）に置く。読むときは最新の `rule_version` を使う
- `ct_items.seq` は 0 から欠番・重複なしで増える。挿入は末尾だけ（CT-DD-02）
- 葉は1行（`line`）・参照・project の集合だけを持つ。知識本文・ツール結果の本文・長い発言の全文は保存しない（CT-FR-06・CT-FR-09）
- 保存する文字列は秘匿化を通した後のもの（CT-DD-02）

### 移行（schema 8 → 9）

- `store/migrate.py` に `MIGRATIONS[9]` を追加し `SCHEMA_VERSION` を 9 にする。既存の移行と同じく `CREATE TABLE IF NOT EXISTS`・`CREATE INDEX IF NOT EXISTS`・`CREATE TRIGGER IF NOT EXISTS` だけで、既存の表と行を変えない。`schema.sql`（schema 1）は変えない
- 控え：既存の `_open_db(query_only=True)` は読み取り系でも控えなしで移行する。そこで移行の入口（`_open_db` の移行分岐）で、どのコマンドが最初でも schema 8 → 9 の前に、既存の `_open_db_as_is` と `_write_backup` で `backups/companion-<日時>.sqlite3` を作る（`backup`・`schedule run` と同じ仕組み）。控えが作れなければ移行しない（終了コード 1）。移行済みの DB では作らない
- 戻し方：schema 9 は表の追加だけ。古いコードは新しい版の DB を `SchemaError` で拒否するため、戻すときは控えを復元する（詳細設計 §12.3）

### `digests` を流用しない理由

- `digests.session_id` は `sessions` を参照し、`sessions.agent_kind` は `codex`・`claude_code` に限られる。Hermes の発言を入れるには既存の CHECK を変える必要がある
- `digests` は1セッションのイベント範囲と1つの `project_id` を持つ。会話木は会話1本と project の集合（0〜複数）を持つ
- `digests` は `learn` の入力（`review_jobs`）になる。流用すると Hermes の会話が知識の作成経路へ混ざり、日次の上限と重複判定の前提も崩れる

## CT-DD-02 取込

**Hermes の DB を読み取り専用で開き、発言は `message_uid` で1件にして末尾へ追記する。モデルは呼ばない（CT-BD-03）**

### 入力元

- 設定 `[conversation].hermes_db`（既定は未設定）。未設定または DB が無いときは何も取り込まず終了コード 0（基本設計 §3）
- 対象のセッション：`sessions.source` が `[conversation].hermes_sources`（既定 `["local"]` **提案値**）に含まれるものだけ。`subagent`・`oneshot` は管理役の会話でないため除く（2026-11-25 Manager の確認：発言のある source は local・oneshot・subagent の3種）
- 開き方：`sqlite3.connect("file:<path>?mode=ro", uri=True)` と `PRAGMA query_only=ON`。書き込み・チェックポイントを起こさない。Hermes の DB は WAL で、`mode=ro` の URI で読めた（2026-11-25 Manager 書き込み中の読み取りは**未検証**）。開けない・ロックされたときは今回の取込を諦め、次回に再試行する
- 実行時に Hermes のコード・プラグインには依存しない。依存するのは DB の表の列だけ。使う列は `session_id`・`message_uid`・`timestamp`・`role`・`content`・`tool_calls`・`tool_name`・`active`・`compacted`・`_compressed_summary` と、位置の最適化に使う `id`（INTEGER 主キー）。`messages` にはほかに `tool_call_uid`・`absorbed_message_uids` がある（2026-11-25 Manager が読み取り専用で確認）。型と各列の意味（`active`・`compacted` の扱い）は実装時に確認する（**要検証**）
- 位置（原ログへの参照）：入力 DB の識別（`source_key`）＋`session_id`＋`message_uid`＋`part`。バイト範囲は使わない（基本設計 §6 の未決への答え）

### 計測の事実（2026-11-25 Manager が読み取り専用で計測）

- 3,500行・`message_uid` は 3,094種
- 同じ `message_uid` の複数行は 389組。本文が異なる組は 197（tool 193・user 3・assistant 1）
- 発言だけを `message_uid` で数えると user 123件・assistant 122件。(session, timestamp, 本文) での重複除去（125・129件）とは単位が違い一致しない。後述の 111件は後者の数え方
- 圧縮の要約は本文の接頭辞（`[CONTEXT COMPACTION`）で11行、`_compressed_summary` で12行

### 入力元の移動（**提案・要検証**）

- `source_key` は実パスのハッシュなので、DB を移すと同じ会話が別の入力元になり全件が二重に入る
- 案：設定の `hermes_db` を変えたときは `ct source adopt --from <旧 source_key>` で、新しい入力 DB を旧 `source_key` と同じ入力元として引き継ぐ（`ct_sources` に別名を足し、`ct_items` は書き換えない）。もう1つの案は、パスでなく DB 内の識別（最小の `id` の行の `session_id`・`message_uid`＝`fingerprint`）を `source_key` にすること。どちらにするかは実装時に決める
- 引き継ぎが無いまま移したときは、UNIQUE が別の `source_key` を区別するため二重に入る。取込は初回の別入力元の検出時に警告を出す（提案）

### 取り込む単位と重複の扱い

| 種別 | 規則 |
| --- | --- |
| user・assistant の発言 | `message_uid` ごとに1件（`part='body'`）。複数行があれば下の採用規則で1版を選ぶ |
| 圧縮の要約・再掲 | `_compressed_summary=1` の行と、本文が `[CONTEXT COMPACTION`・`[PRIOR CONTEXT`・`[STILL IN PROGRESS`・`[Your active tas` で始まる行は発言として数えない（件数だけ記録）。残る版がないメッセージは項目にしない |
| tool の行 | 本文を取り込まない（CT-FR-09）。委任・返却の識別（下記）に当たるものだけ項目にする |

本文が異なる版の採用規則（**提案・要検証**）

1. 圧縮の要約・再掲の版を除く
2. 残りのうち最初の行（`id` が最小）を採る。採った版の本文が空なら、発言の項目は作らない（後の版で置き換えない）。根拠：本文が異なる4組すべてで元の発言は最初の行だった（2026-11-25 Manager が読み取り専用で確認）。最大バイト数の版を採ると、圧縮の要約（58,952字・136,820字）を発言として採ってしまう
3. 採った版の `content_hash` を `ct_items` に残す（**版の固定**）。採らなかった版は件数（`variants_ignored`）だけ記録する
4. 一度項目にした `message_uid` に後から別の版が現れても、項目は変えない（不変・冪等）
5. 取込後に原文を引くとき（要約・展開）は、原文の候補の版から固定した `content_hash`（秘匿化後）が一致するものを選ぶ。一致する版があれば、採用規則 2 で選ばれる版が別でもそれを使う。一致する版が無いときだけ「元の発言が変わった」とする（展開は表示に印を付け、要約はせず葉を `omitted`（`reason='source_changed'`）にする）

規則2は4組の実例だけで確認した。件数が増えて外れたときは本書を改訂する。

### 委任・返却の識別（**提案・要検証**）

- 委任・返却は tool 呼び出しとその結果の中にあり、発言の行だけでは拾えない
- 実データの形（2026-11-25 Manager が確認）：`tool_calls` は JSON 配列で、要素は `call_id`・`function`（`name`・`arguments`）などを持つ。委任・返却のコマンドは `function.name='terminal'` の引数の中にある。tool の行は `tool_call_id` を持つ
- 識別規則の案：assistant の `terminal` 呼び出しのうち、`src/cos_orchestrator/pi_delegate.py`・`orca orchestration send`・`orca orchestration worker-start` の実行を `delegate`、`src/cos_orchestrator/pi_task_return.py` の実行を `return` とする。ファイルを読むだけの呼び出しと `--help` は除く
- 以前の案（参考）：assistant の tool 呼び出しのうち、Task Workspace の操作（`src/cos_orchestrator/task_workspace.py`・`src/cos_orchestrator/pi_task_return.py` の呼び出しなど既知のコマンド）を含むものを `delegate`、その tool 結果のうち返却の記録を含むものを `return` とする（`part` は `call:<n>`・`result:<n>`）
- 項目の1行：コマンド名・タスク ID・1行目の要点だけ（512 バイトまで）。結果の本文は取り込まず、タスク ID を `ct_refs`（`task`）に残す
- 既知のコマンドの一覧と引数の取り出しは実装時に Hermes の実データ形式で確認する。識別できない呼び出しは項目にしない（取りこぼしは件数で見える）

### 連番と遅着

- 連番は取込時に追記で振る。重複（既存の UNIQUE に当たる項目）を除いた後に振るので、欠番は出ない。バッチ内は (`occurred_at`, `session_id`, `id`) の順に並べ、既存の末尾の次から連番を付ける。途中へ挿入しない
- 既存の項目より古い `occurred_at` で後から見つかった発言は、末尾に追加し `late=1`（「遅着」の印）を付ける。原ログの時刻 `occurred_at` はそのまま残す
- 複数のセッションは、取り込んだ順に同じ会話へ連ねる（基本設計 §6 の未決への答え）。セッション境界は `ct_items.session_id` の変化で分かる
- 書き込みは1つの `write_transaction` で行い、失敗したときは連番の欠落・重複を残さずに戻す（CT-BD-07）

### 秘匿化

- 既存の `Redactor.redact_text`（詳細設計 §8.1）を、項目の1行・`content_hash`・要約のモデル入力の前に必ず通す。モデルの出力も保存前に通す。表示にも同じ関数を通す
- 1項目の検出が上限（既存 `MAX_HITS_PER_EVENT`）を超えたら本文を保存せず、葉を `omitted`（`reason='redaction_overflow'`）にする。元の発言の位置は残る。`line` は固定文「（秘匿化の検出が多く本文を省略）」
- `content_hash` は秘匿化後の本文の sha256。版の固定の規則（CT-DD-02 の採用規則 5）で、再取得した候補の秘匿化後ハッシュと比べる。一致する版が無いときだけ「元の発言が変わった」と表示する

### 冪等性と watermark

- 同じ入力を2回取り込んでも `ct_items` は増えない（UNIQUE (`source_key`,`session_id`,`message_uid`,`part`) への `INSERT … ON CONFLICT DO NOTHING`）
- `ct_watermarks.last_rowid`（Hermes の `id` の最大値）より後の行だけを読む。`fingerprint`（最小の `id` の行の `session_id`・`message_uid`）が変わった、または最大の `id` が `last_rowid` より小さいときは DB が置き換わったとみなして全件を読み直す。`ct ingest --full` でも読み直せる。読み直しても UNIQUE により重複しない
- 既存の行の本文が後から書き換わる場合は watermark では検出できない。`--full` と `content_hash` の比較で扱う（**要検証**）
- 実行は `WriterLock`（既存）の下で行い、ロックが取れなければ終了コード 3

### Claude Code JSONL 入力（AIDD-074・AIDD-076）

- `[conversation].claude_jsonl` の明示指定に加え、SessionStart フックが記録した対応のうち Orca `agent show <id> --json` でタイトル接頭辞 `COS Orchestrator |` を確認できた transcript だけを読む。本文内の ID による識別やログ探索はしない。
- SessionStart 入力の `session_id`・`transcript_path` と `ORCA_AGENT_SESSION_ID` を `$COS_MEMORY_HOME/conversation/claude-sessions.json` に記録する。判定できない対応は保留し、`ct ingest` 時にも再判定する。いったん認定された対応は Orca が使えない間も読み込みを継続する。ファイル置換時を含め各 transcript は既存の source key・offset watermark・message UID 重複排除を使う。
- 導入はオーケストレーターの起動ディレクトリ（許可 project 内）で `python3 -m cos_memory hook install claude --project-dir <起動ディレクトリ>` を実行する。既存の project-local SessionStart hook に統合される。起動ディレクトリが許可 project 外なら設定の `projects.paths` に追加してから導入する。導入先の設定変更は明示的に行う。
- Claude Code の既存アダプタを通し、user/assistant の本文イベントだけを取り込む。`isSidechain=true` は除外し、`uuid` を原レコード識別子として使う。tool の本文・メタデータは会話項目にしない。
- 完全な改行終端行までを読み、ファイル識別子（device/inode）と byte offset を watermark に持つ。途中行は次回へ残し、ファイル置換・縮小時は先頭から読み直す。
- 原文展開は指定 JSONL を再読込し、同一 sessionId/uuid の本文を秘匿化・hash 照合して表示する。Claude 用 watermark は Hermes の `ct_watermarks` と分ける。既存 Hermes source の kind と項目、会話木ノードは変更しない。

## CT-DD-03 木の生成

**葉 `node(0,i)` と親 `node(l,i)` を、準備できたノードのキューから1件ずつ作る。モデルは要約が要るときだけ呼ぶ（CT-BD-06・CT-BD-07）**

### ノードの規則

- 改行の正規化（保存時に1回）：葉・連結の `line` は、改行（CRLF・CR・LF）を空白へ置き換えて保存する。表示時には変えない。512 バイトの判定は正規化後のバイト数で行う。連結は正規化後の子の `line` を半角空白1つで連ねる（`line` は常に1行）

- 葉 `node(0,s)`：項目 `seq=s` の秘匿化後の本文（バイト数は UTF-8）
  - 512 バイト以下：同じ文を `line` にする（`kind='verbatim'` モデルを呼ばない 「葉の1行に残す」A の決定）
  - 512 バイト超：要約を `line` にする（`kind='summary'`）。モデルへ渡すのは秘匿化後の本文。長すぎる入力は `review_max_input_tokens`（既存 4,000 トークン）まで先頭から切り詰める（**提案**）
  - 要約の前に、固定した `content_hash` に一致する版が原文に無い（元の発言が変わった）：要約せず `kind='omitted'`、`reason='source_changed'`、`line` は固定文「（元の発言が変わった）」。版の選び方は CT-DD-02 の採用規則 5
  - 要約の前に元の発言が消えている：`kind='omitted'`、`reason='source_gone'`、`line` は固定文「（元の発言なし）」。木の連続性を保つ
- 親 `node(l,i)`（`l≥1`）：2つの子 `node(l-1,2i)`・`node(l-1,2i+1)` が両方あるときだけ作る。覆う連番は `2^l` 件で、始点は `2^l` の倍数
  - 子の `line`（正規化後）を空白で連結して 512 バイト以下ならそのまま `line` にする（`kind='concat'` モデルを呼ばない）
  - 超えたら、2つの子の `line` を入力に要約する（`kind='summary'`）
- 要約の出力：1行のプレーンテキスト。空・改行を含む・512 バイト超なら不正応答として失敗に数える。上限の 512 は**作者の設計値で COS では未検証**。設定 `line_max_bytes` で変える
- 作ったノードの `provider`・`model`・`effort` を残す（`summary` のみ）

### project の集合の和

- 葉：規則 v1（決定的）。(a) 参照から（`task` は Task Workspace の記録、`knowledge` は知識の scope、`log` は `events`→`sessions.project_id`）、(b) 本文に現れる設定済みの project の ID・パス。1件以上当たれば `set`、参照が解決できなければ `unknown`、規則を通して当たらなければ `none`
- 親：子が1つでも `unknown` なら `unknown`（判明している分は `members` に残す）。それ以外は子の和集合（全部 `none` なら `none`）
- 判定は追記専用（CT-DD-01）。規則の版を上げたら新しい `rule_version` で追記する。親の再計算はモデルを使わず、実行役の費用に数えない
- 再判定の起動（**提案**）：規則の版（コードの定数）が `ct_projects` の最新の `rule_version` より新しいとき、`ct build` の冒頭で未判定の版の分を葉から順に追記する。単独では `ct build --reproject`（モデルを呼ばない）で起動する。`ct sync` は `ct build` を呼ぶので自動で走る

### キューと選択

- 項目を追加したとき、葉が要約を要するなら `ct_work` に `ready` で入れる。ノードを作ったとき、兄弟もあれば親の `ct_work` を作る（同じトランザクション）。木全体を走査しない
- 選ぶ順：`state='ready'`（または `retry_wait` で `next_attempt_at` を過ぎたもの）を `level` の小さい順・`idx` の小さい順に取る。モデルを呼ばない葉と `concat` の親は上限に数えず、毎回すべて処理する
- 1回の実行で呼ぶモデルの回数は `--limit`（既定 5 学習の既存と同じ**提案値**）まで

### 日次の上限と実行順（CT-FR-10）

- 実行役は既存の `make_provider` と `Provider`（`review/provider.py`）を使う。選び方は `learn` と同じ（`--provider --model --effort` → `[review]`）。ツールは使わせない（詳細設計 §10.7）
- 上限は `learn` と共用する `review.daily_token_budget`（既定 200,000 トークン）。消費は `audit_metrics` に `job_kind='ct_summary'` で記録する（入力・出力・所要時間）。usage が得られなければ文字数÷3（既存）
- 当日の合計は `learn` と `ct_summary` の和。合計が上限以上なら要約を止め、終了コード 4。取込・葉の追加・モデルを呼ばない連結は続ける
- 実行順（**提案**）：`learn` を先に走らせ、残りで会話木の要約を走らせる。`learn` の日次の集計も `ct_summary` を含む和に変える（実装時に1か所）。`schedule run` からは `learn` の後に呼ぶ
- 実行役の利用上限は失敗に数えない（既存と同じ）。停止して終了コード 4

### 未生成・失敗・超過時

| 事象 | 動作 |
| --- | --- |
| 実行役の失敗・不正応答 | `attempts` を 1 増やし `retry_wait`（`next_attempt_at` = 現在 + `attempts × retry_wait_minutes`）。種別（例外のクラス名）ごとの件数を表示する |
| 試行が `max_attempts`（提案値 3）に達した | `failed`。自動では再試行せず、`ct build --retry-failed` で `ready` に戻す |
| 実行役の失敗が3回続いた | 実行を止める（既存の `MAX_PROVIDER_ERRORS` と同じ）。終了コード 1 |
| 日次の上限・利用上限 | 残りは `ready` のまま。翌日以降に続きから |
| 入力が上限を超える | 切り詰めて実行する（上記）。切り詰めても空なら失敗 |

- 未生成のノードは view・展開で「未要約」と表示し、原文または子へ展開できる（基本設計 §3）。親は子が両方そろうまで作らない。葉が未生成の間、その親は待つ

## CT-DD-04 view

**view は読み込み用に縮約した並びで、保存して再構築しない。縮約は「新しい側ほど細かく、古い側ほど粗く」の順（CT-BD-02・CT-BD-08）**

### 並びと縮約

- view は `(level, idx)` の列で、連番 `[0, T)` を欠落・重複なく覆う。`T` は会話の項目の件数（`ct_items` の行数）
- 最初は項目ごとの葉の並び。上限を超えたら縮約する
- 縮約の候補は、view に連続して並ぶ同じ `level` の兄弟 `node(l,2k)`・`node(l,2k+1)` のうち、**親 `node(l+1,k)` が生成済みのペアだけ**
- 優先度：`due = (T − last) / 2^l`。`T` は会話の件数。`last` はペアの最後の発言の連番（終端を含む）で、`last = (k+1)·2^(l+1) − 1`。終端の次の番号 `(k+1)·2^(l+1)` を使うと原案と順序が変わる。始端から測らない（測ると順序が変わる）。根拠：Manager が 2026-11-25 に独自の照合（2進カウンタの push と 3,000 ステップ、毎回 push の行数まで縮約）を実行し、最後の発言は 3,000/3,000 一致、終端の次は 241/3,000、始端は 241/3,000。最大の `due` のペアを親1つに置き換える。同率は古いペア（`last` が小さい方）
- 上限を超えた時点で、サイズが目標以下になるまで繰り返し縮約する（まとめて縮約する）
- 候補が尽きて目標に届かないとき（親が未生成）は、そこで止めて警告を表示する。view は上限を超えたまま保存し、終了コード 0

### 閾値

| 設定 | 値 | 区分 |
| --- | --- | --- |
| `view_limit_bytes` | 128,000 | 作者の設計値 COS では未検証（CT-GAP-02） |
| `view_target_bytes` | 64,000 | 作者の設計値 COS では未検証 |

- 設定で変えられる。COS の実データで計測してから決める（CT-DD-08）
- view のサイズは、表示用に整えた各行のバイト数の和

### 表示の形式（提案）

- 1行：`<id>:<n> <日時> <project> <line>`。`id` は始点の連番、`n` は件数（2 の冪）。展開の引数にそのまま使える
- 未生成の項目は `<id>:1 … [未要約]`（`ct_view_entries.pending=1`）。project が `unknown` の行には「未判定」を付ける

### 保存と再読込

- `ct view --refresh` が新しい view を作る。入力は直前の view だけ：(1) 未生成だった葉・親のうち、ノードが作られたものを置き換え、(2) 直前の `T` 以降の項目を葉で末尾に足し、(3) 上限を超えたら縮約する。会話全体から作り直さない
- 作った view は `ct_views`（描画済みの `body` と `T`・サイズ）と `ct_view_entries`（区間の並び）に保存する。`ct view`（引数なし）は最新の保存を読むだけ（モデル・書き込みなし）

### 欠落・重複の検査

- 保存の前に検査する：先頭の始点が 0、各行の始点が前の行の終端、最後の終端が `T`、各行で始点が `n` の倍数。1つでも外れたら保存せず終了コード 1
- `ct check` は保存済みの最新の view と `ct_items`（`seq` の連続）・`ct_nodes`（親の2つの子が存在）を同じ規則で検査し、問題の位置を表示する

### 管理役への渡し方（CT-GAP-02）

- 毎回渡すのは `index.md` だけ（CT-DD-07）。view は必要なときに管理役が `ct view` で読む。常時注入に view を含めない

## CT-DD-05 展開と検索

**枝 → 元の発言 → 知識・タスク・原ログの順に読み進める。指定が正しいかを先に検証する（CT-BD-04・CT-BD-05）**

### 展開 `ct expand --id ID --size N [--project P]`

入力検証（満たさなければ終了コード 2）

- `N` は 1 以上の 2 の冪（`N & (N-1) == 0`）。`ID` は 0 以上で `N` の倍数。`ID + N ≤ T`（完成したノードだけ）。いずれも整数
- 対応するノードがまだ無いとき（未生成）は「未要約」と表示し、子（`N>1`）または元の発言（`N=1`）を表示する

出力

- `N ≥ 2`：2つの子の `<id>:<n> line` を表示する
- `N = 1`（葉）：1行・時刻・種別・参照を表示し、続けて元の発言を表示する。元の発言は入力 DB を読み取り専用で開いて位置（`session_id`・`message_uid`）から引き、秘匿化したうえで、固定した `content_hash` に一致する版を選んで出す（CT-DD-02 の採用規則 5）。一致する版が無いときだけ表示に「元の発言が変わった」の印を付ける（採用規則 2 の版を出す）
- 参照は型ごとに表示する：知識（ID・版・「当時」の本文と「現在」の状態と版 取り消し済みは取り消しを示す）、タスク（ID）、ログ（`source_id`・世代・バイト範囲 `ident` が現在の `head_hash` と違えば「ログの世代が変わった」）
- 元の発言が引けない（DB がない・行が消えた）：「元の発言なし」。葉の1行と参照は残る。短い発言は葉の1行が同じ文なので内容は読める

### project による枝の省略（`--project P`）

- 子ごとに `ct_projects` の最新の `rule_version` を見る
  - `none` → 省く
  - `set` で `P` を含まない → 省く
  - `set` で `members == {P}` → そのまま表示する
  - `set` で `P` を含み他の project も含む（混在した親）→ 要約文から project だけを抜き出せないので、子へ展開して同じ規則を再帰的に適用する（葉まで）
  - `unknown` → **省かない**。「未判定」を付けて表示する（取りこぼし防止 CT-GAP-04）
- 既定（`--project` なし）は何も省かない

### 会話木の検索 `ct search <query> [--project P] [--limit N]`

- 問いを NFKC で正規化し、英数字の語と、かな・漢字の連続（2文字以上）を語として取り出す。`ct_nodes.line` の部分一致（`LIKE`）で、一致した語の数の多い順に表示する（既定 `--limit` は 10 **提案値**）
- 結果の各行に `<id>:<n>` を付ける。展開へ移れる。`--project` は上の省略の規則を使う
- 全体を走査してよい（`line` は 512 バイト以下で、モデルを呼ばない）。FTS5 は使わない（現状作成していない 詳細設計 §6.2）

### 知識の検索 `knowledge search <query> [--project ID] [--limit N]`

- 現在の CLI は一覧・追加・取り消しだけで検索がない。`knowledge` の下に操作を追加する
- 公開中（`status='published'`）の `memory_entries.statement` と、`skills` の `name`・`skill_versions.content` を、上と同じ語の取り出しで部分一致検索する。取り消し済みは出さない
- `--project`：`scope` が一致するものだけ（既存の project 境界を維持する）。`--project` なしは `knowledge list` と同じ範囲
- 出力は `knowledge list` と同じ形式（ID・版・由来・本文）に「一致した語」を足す
- FTS5 への置き換えは、FTS5 が使えるか未確認の環境（Pi）の確認後に別件とする（**要検証**）

### 知識から会話木へ戻る `ct origin <knowledge_id> [--version V]`（CT-FR-03）

- 会話木から探す：`ct_refs` を (`ref_type='knowledge'`, `ref_id`, `version`) で逆引きし、該当する葉と `<id>:1` を表示する。葉から展開へ移れる（葉が持つ知識 ID の逆引きで実現する）
- 会話木に無い知識は、出所の記録を表示する：`knowledge_origins`（手動／自動・実行役・モデル）と `provenance` の digest から `events` の範囲（`source_id`・世代・バイト範囲）。これは Codex・Claude Code の原ログへ戻る既存の経路
- **注意**：現在の `learn` は Codex・Claude Code の会話の digest だけから知識を作り、管理役（Hermes）の会話からは作らない。したがって現状、会話木の葉に紐づく知識は存在しない。`ct origin` は多くの知識で「会話木の出所なし・原ログの出所はこれ」を表示する。会話木の葉に知識が紐づくのは、次のどちらかが実装されたとき（本書の範囲外）
  - 管理役の会話から知識を作る経路を追加する
  - 管理役の発言・委任・返却に現れた知識 ID・版を、取込時に型付き参照（`knowledge`）として葉へ付ける（識別は要検証）
- CT-FR-03 の受け入れ基準（会話由来の知識から葉へ到達）は、テストでは葉に `knowledge` 参照を持つ固定のデータで確認する（CT-DD-08）

## CT-DD-06 振り分け

**決定的な規則を先に使う。既定は会話木。結果が空なら反対側も探す。判定と探した側を必ず出力に示す（CT-BD-05）**

### 規則 v1

入力は問いの文字列。NFKC で正規化して、次の順に判定する。手がかり語は規則の版 `route_rule_version` とともにコードの定数にし、モデルを使わない。

| 順 | 条件 | 判定 | 探す順 |
| --- | --- | --- | --- |
| 1 | 「今も」「まだ有効」「最新か」「古くなって」「今でも正しい」など、現在の正しさを問う語を含む | `verify`（両方必要） | 知識の現行版と作業状態を確認し、会話木で出所の発言も探す |
| 2 | 知識の手がかり語（「手順」「やり方」「方法」「ルール」「規約」「コマンド」「設定」「どう書く」「どうやる」）を含み、過去を指す語を含まない | `knowledge` | 知識 → 空なら会話木 |
| 3 | 上のどれでもない | `tree`（既定） | 会話木 → 空なら知識 |

- 過去を指す語：「さっき」「前に」「昨日」「先日」「以前」「何を頼」「依頼」「判断」「返却」「どうなった」「いつ」
- 手がかり語の両方を含むときは、過去を指す語があれば `tree`、なければ `knowledge`
- 問いの形（疑問符・文末）は判定の主因にしない（判別力が低い）。手がかり語が1つもなければ `tree`
- 語の一覧は初期案（**提案・要検証**）。実運用で外れた問いを記録し、版を上げて直す

### 反対側へ切り替える条件（CT-FR-05）

- 探した側の結果が空（検索の一致なし）なら、反対側を探す。反対側も空なら両方空と表示する
- 結果が空でも `verify` は両方を探す（切り替えの対象外）
- 空の定義：`ct search` は一致0件、`knowledge search` は一致0件。取り消し済みの知識だけが一致したときは空として扱い、取り消しの事実を付記する

### `verify`（CT-FR-04）

- 知識を指定する（`ct ask "<問い>" --knowledge <ID>`、または検索で最上位の1件）。確認した知識の ID・版・状態（公開中／取り消し済み／新しい版あり）と、作業状態の確認結果を出力に含める
- 作業状態の確認は Task Workspace の読み取り操作を呼ぶ（呼ぶコマンドの選定は実装時 未決事項）。得られない場合は「作業状態を確認できなかった」と表示し、会話木の要約だけで「正しい」と答えない

### 出力

- 1行目：`route=<tree|knowledge|verify> rule=<route_rule_version> cue=<手がかり語|なし> searched=<tree,knowledge> empty_first=<true|false>`
- 続けて、各側の結果（上位 `--limit` 件）に、その側を示す見出しを付ける
- 結果が全体で空のときは終了コード 0 で「結果なし」と表示する（エラーではない）

## CT-DD-07 CLI と接続

**共通の操作を CLI として出し、Hermes などへの接続は薄い層に分ける。毎回渡すのは `index.md` だけ（CT-BD-08）**

### サブコマンド案

| コマンド | 内容 | 書込 | モデル |
| --- | --- | --- | --- |
| `ct ingest [--full]` | 入力 DB を読み取り専用で取り込む（CT-DD-02） | する | なし |
| `ct build [--limit N] [--retry-failed] [--dry-run] [--provider P --model M --effort E]` | 準備できたノードを作る（CT-DD-03）。`--dry-run` は要約が要る件数と入力トークンの見積りだけ（モデルを呼ばない） | する | あり（要約のみ） |
| `ct view [--refresh]` | 最新の保存を読む／新しい view を作って保存（CT-DD-04） | `--refresh` のみ | なし |
| `ct expand --id ID --size N [--project P]` | 枝・元の発言・参照の展開（CT-DD-05） | しない | なし |
| `ct search <query> [--project P] [--limit N]` | 会話木の検索 | しない | なし |
| `ct ask <問い> [--project P] [--knowledge ID] [--limit N]` | 振り分けと探索（CT-DD-06） | しない | なし |
| `ct origin <knowledge_id> [--version V]` | 知識から会話木・原ログへ | しない | なし |
| `ct index [--write]` | `index.md` を作る。`--write` で置き場所へ書く | `--write` のみ | なし |
| `ct sync [--limit N]` | `ct ingest` → 登録済み全会話（mainを先頭、以降ID昇順）のbuild → 各会話の`ct view --refresh`・`ct index --write`を順に実行。`--conversation`指定時は従来どおり指定会話のみ | する | あり（要約のみ。limitは同期全体の合計） |
| `ct status` | 件数・未要約・失敗・最終取込・直近の消費トークン | しない | なし |
| `ct check` | 連続性・親子・view の検査（CT-DD-04） | しない | なし |
| `knowledge search <query> [--project ID] [--limit N]` | 知識の検索（CT-DD-05） | しない | なし |

- 読み取り系は `_open_db(query_only=True)`（古い版は移行してから読む 移行の前に控えを作る CT-DD-01）。書き込み系は既存の `WriterLock` を取る。要約中はロックを持たず、ノードの保存だけ短いトランザクションで行う（詳細設計 §10.2）。ノードの主キーの衝突は無視する
- 実行は既存と同じ `PYTHONPATH=src python3 -m cos_memory ct <サブコマンド>`

### 終了コード（既存に合わせる）

| コード | 意味 |
| --- | --- |
| 0 | 成功（取り込む対象なし・検索の結果なし・未生成が残ることを含む） |
| 1 | 想定外のエラー、`ct check` の不整合、view の欠落・重複、実行役の失敗が続いて停止 |
| 2 | 設定の誤り・引数の検証エラー（`ct expand` の `N` や `ID` が不正 など） |
| 3 | 他のプロセスがロック中で今回は実行せず |
| 4 | 日次のトークン上限・実行役の利用上限で要約を延期（既存 §11 と同じ） |

### `index.md`

- 置き場所：`$COS_MEMORY_HOME/conversation/index.md`（権限 0600 同じディレクトリに一時ファイルを書いて `rename` で置き換える）
- 作るのは `ct index --write`（`ct sync` から呼ぶ）。内容は DB からの派生で、いつでも再生成できる
- 内容（上から）
  1. 見出しと状態：更新時刻・会話・件数 `T`・最新の view の番号とサイズ・未要約の件数・最終取込の時刻
  2. 使い方：`ct view`・`ct expand`・`ct search`・`ct ask`・`ct origin` と、引数の形式（`<id>:<n>`）を各1行
  3. 直近の発言：最新の葉 `R` 件の `<id>:1 時刻 種別 line`（`R` は `index_recent_items` 既定 8 **提案値**）
- 上限：`index_max_bytes`（既定 4,096 **提案値 要検証**）。超えるときは「直近の発言」の件数を減らす。「状態」と「使い方」は削らない
- 本文の全文・知識本文・ツール結果は載せない

### 会話後に呼ぶ入口と Hermes への接続

- 短命 CLI として `ct sync` を、管理役の会話が終わった後に呼ぶ。常駐しない（既存の方針）。呼び出し元の候補は(1) 管理役の終了後の手動実行、(2) `schedule run` の `learn` の後、(3) Hermes 側の会話後フック（未検証）
- 薄い層の仕事は2つだけ：(1) 管理役の毎回の入力に `index.md` を含める、(2) 管理役が必要なときに `ct` の各コマンドを実行できるようにする（シェルの実行手段）。どちらも Hermes の context engine へ組み込まない。その接続は**未検証**で、COS の `~/.cos` 側の設定（COS-001）は本書の範囲外
- 実行時に Hermes のコード・プラグインに依存しない。依存するのは入力 DB の列だけ（CT-DD-02）。Hermes がなくても、既存の木・知識・`ct expand` は動く
- 作業セッションは木へ書かない。作業セッションの返却は、管理役の会話の1件（`return`）として管理役の DB に入り、次の取込で葉になる（CT-BD-07）

### 設定 `[conversation]`

| キー | 既定 | 区分 |
| --- | --- | --- |
| `hermes_db` | 未設定 | 既存の資産の位置（ユーザーが設定） |
| `hermes_sources` | `["local"]` | 提案値 |
| `line_max_bytes` | 512 | 作者の設計値 COS では未検証 |
| `view_limit_bytes` / `view_target_bytes` | 128,000 / 64,000 | 作者の設計値 COS では未検証 |
| `max_attempts` | 3 | 提案値 |
| `retry_wait_minutes` | 60 | 提案値 |
| `index_max_bytes` / `index_recent_items` | 4,096 / 8 | 提案値 要検証 |

- 日次の上限は新しい設定を作らず、既存の `[review].daily_token_budget`（既定 200,000）を使う

## CT-DD-08 テストと計測

**単体テストと Mock の自動 E2E、定量的な計測だけ。モデル品質の評価は行わない（`AGENTS.md` の検証の範囲）**

### テスト（標準の `unittest`・追加依存なし）

固定の入力：テスト内で一時 SQLite を作る Hermes 風の DB（列は CT-DD-02 の「使う列」だけ）。同じ `message_uid` の複数行（本文が同じ・異なる）・圧縮の要約の接頭辞の行・遅れて現れた発言・tool の行・委任と返却を含む。実行役は既存の `fake` 相当の Mock（固定の1行を返す・失敗を返す・利用上限を返す）。

| テスト（`tests/`） | 内容 | 対応 |
| --- | --- | --- |
| `test_ct_store` | schema 9 の移行（8→9・新規）・読み取り系コマンドが最初でも移行前に控えを作る・主キー・UNIQUE・不変（UPDATE・DELETE が失敗）・`unknown` と `none` の区別 | CT-FR-06 |
| `test_ct_ingest` | `message_uid` で1件・採用規則と版の固定（`content_hash` 一致の版を選ぶ・一致なしで `source_changed`）・欠番なし（重複除去後に連番）・圧縮の除外・遅着の末尾追加と `late=1`・連番の連続・2回取込で増えない・DB なしで終了コード 0・読み取り専用で開く（書き込みが失敗する）・秘匿化の適用・tool 本文を保存しない | CT-FR-08、CT-FR-09 |
| `test_ct_tree` | 葉 512 バイト以下は同文・超えたら要約・子の合計が上限以下なら連結でモデル未呼出・親の区間（`2^l` 件・倍数始まり）・project の和（`unknown`・`none`・`set`）・`source_gone` の葉 | CT-FR-06、CT-FR-08 |
| `test_ct_budget` | 日次の上限（`learn` と共用の和）で停止し終了コード 4・利用上限は失敗に数えない・再試行の回数と `failed`・キューから選び全走査しない | CT-FR-10 |
| `test_ct_view` | `due` の式と同率の規則・push との照合（2進カウンタの push と毎回 push の行数までの縮約を独自に実行し、`last=(k+1)·2^(l+1)−1` の選び方と 3,000 ステップで一致）・親が未生成のペアを縮約しない・上限超過でまとめて縮約・保存と再読込が同じ・欠落・重複の検査（壊した view を検出） | CT-FR-07、CT-FR-08 |
| `test_ct_expand` | 引数の検証（2 の冪でない・倍数でない・範囲外で終了コード 2）・枝→葉→元の発言→参照・参照切れで「元の発言なし」・`--project` の省略（`unknown` は省かない・混在した親は展開）・知識の版の「当時」と「現在」 | CT-FR-03、CT-FR-06、CT-FR-07 |
| `test_ct_route` | 規則 v1 の判定（表の各行）・空なら反対側・`verify` が版と作業状態を出す・出力の1行目 | CT-FR-01、CT-FR-02、CT-FR-04、CT-FR-05 |
| `test_ct_search` | `ct search`・`knowledge search`（取り消し除外・project 境界） | CT-FR-01、CT-FR-02 |
| `test_ct_index` | `index.md` の内容・上限・原子的な置き換え・常時注入に view を含まない | CT-FR-07 |
| `test_ct_origin`（CT-IMPL-05 用） | `ct origin` が葉に `knowledge` 参照を持つ固定の知識から葉と原ログへ到達し、会話由来でない知識は出所の記録を示す。`ct ask` の `verify` が知識の版と作業状態を出す（`ct_refs` は固定のデータで直接入れる） | CT-FR-03、CT-FR-04 |
| `test_ct_e2e`（CT-IMPL-06 用 Mock の自動 E2E） | 固定の Hermes 風 DB → `ct sync` → `ct view` → `ct expand` で葉と元の発言まで到達。`ct ask` が会話木と知識を呼ぶ | CT-FR-01、CT-FR-02、CT-FR-05、CT-FR-07 |

- 差分確認：`PYTHONPATH=src python3 -m unittest tests.memory.<対象モジュール>`。全件は `./check.sh`（バッチ後段）
- 実際の Hermes の DB・実モデルを使うテストは自動テストに含めない（実モデルでの要約は実装時にオーナーの承認が必要）

### 計測項目（定量だけ）

| 段 | 項目 |
| --- | --- |
| 取込 | 読んだ行数・追加した項目数（種別別）・圧縮で除いた件数・`variants_ignored`・遅着の件数・所要時間 |
| 生成 | ノード数（`kind` 別）・モデルの呼出回数・入力・出力トークン・呼出ごとの応答時間・失敗数（種別別）・`failed` と `ready` の件数・停止の理由 |
| view | 行数・バイト数・縮約の回数・縮約できなかった件数・欠落・重複の検査の結果 |
| 読み出し | `ct expand`・`ct search`・`ct ask` の応答時間・結果の件数・振り分けの判定（`tree`・`knowledge`・`verify` の件数）・切り替えが起きた回数 |
| index | `index.md` のバイト数 |

- 記録先：トークン・所要時間は `audit_metrics`（`job_kind='ct_summary'`）、件数は `ct status` の表示と実行ログ（ID と件数だけ 詳細設計 §12.2）

### CT-FR-10 の計測方法

1. `ct build --dry-run` で、要約が要る葉の数・親の数の上限（連結で済まない分は取込後でないと分からない）・入力トークンの見積り（文字数÷3 既存）を出す。モデルは呼ばない
2. Mock の実行役で、`daily_token_budget` を小さくしたとき上限で停止して終了コード 4 になること、停止後に取込と連結が続くことを自動テストで確かめる（`test_ct_budget`）
3. 実運用では、実モデルの要約を実行したときの `audit_metrics` の入力・出力トークンの日次の合計を、`daily_token_budget` と `learn` の消費と並べて見る。受け入れ基準は「要約の合計が日次の上限内で、上限到達時に実行が停止する」
4. 参考の件数（2026-11-25 Manager が読み取り専用で計測 4日分）：発言だけなら要約が必要な葉は 111件（512 バイト超 user 125件中8件・assistant 129件中103件）。数え方は (session, timestamp, 本文) で、`message_uid` の 123・122件とは単位が違う。実際のトークン数は未計測で、上記 1・3 で取る

モデルの要約の品質・知識の質の評価は行わない。届いたフィードバックだけを改善の対象にする。

## 実装の順序

**縦に切る。最初の1件で、モデルなしに Hermes の発言を取り込み、葉と展開で元の発言まで読める。1件ずつ進める**

| ID | 利用者の操作 | 確認コマンド | 入力元の CT-FR | 依存 |
| --- | --- | --- | --- | --- |
| CT-IMPL-01 | `ct ingest` で Hermes の会話を取り込み、短い発言が葉の1行になり、`ct expand` で葉から元の発言・参照まで読める（モデルなし） | `PYTHONPATH=src python3 -m unittest tests.memory.test_ct_store tests.memory.test_ct_ingest tests.memory.test_ct_expand` | CT-FR-06、CT-FR-07、CT-FR-08、CT-FR-09 | なし |
| CT-IMPL-02 | `ct build` で長い発言と親が要約され（Mock）、日次の上限で止まって翌日に続きから進む | `PYTHONPATH=src python3 -m unittest tests.memory.test_ct_tree tests.memory.test_ct_budget` | CT-FR-08、CT-FR-10 | CT-IMPL-01 |
| CT-IMPL-03 | `ct view --refresh` と `ct index --write` で入口を読み、`ct expand --project` で枝を絞って辿る | `PYTHONPATH=src python3 -m unittest tests.memory.test_ct_view tests.memory.test_ct_index tests.memory.test_ct_expand` | CT-FR-07、CT-FR-08 | CT-IMPL-02 |
| CT-IMPL-04 | `ct ask`・`ct search`・`knowledge search` で問いが振り分けられ、空なら反対側が探される | `PYTHONPATH=src python3 -m unittest tests.memory.test_ct_route tests.memory.test_ct_search` | CT-FR-01、CT-FR-02、CT-FR-05 | CT-IMPL-01 |
| CT-IMPL-05 | `ct origin` で知識から葉・原ログへ戻り、`ct ask` の「今も正しいか」が知識の版と作業状態を示す | `PYTHONPATH=src python3 -m unittest tests.memory.test_ct_route tests.memory.test_ct_origin` | CT-FR-03、CT-FR-04 | CT-IMPL-04 |
| CT-IMPL-06 | 会話後に `ct sync` を呼ぶと取込から `index.md` の更新までが1回で進み、`schedule run` が `learn` の後に呼ぶ | `PYTHONPATH=src python3 -m unittest tests.memory.test_ct_e2e` | CT-FR-07、CT-FR-10 | CT-IMPL-03、CT-IMPL-05 |

- 起票は1件ずつ（このレビューの後）。各件は schema 9 を CT-IMPL-01 で導入し、以降は追加の表を作らない
- CT-IMPL-01 の移行は、`_open_db` の移行分岐で、どのコマンドが最初でも schema 8 → 9 の前に控えを作る（読み取り系を含む CT-DD-01）。`ct_watermarks.last_rowid` は Hermes の `id` を入れる列
- 実モデルでの要約の初回の実行・Hermes の設定変更は、実装時にオーナーの承認を取る（AIDD-062 のチケット）

## 未決事項

- 本文が異なる版の採用規則（最初の行の版と、取込後の `content_hash` による版の固定）は4組の実例だけで確認（CT-DD-02・要検証）
- 委任・返却の識別規則（既知のコマンドと引数の取り出し）は提案。Hermes の tool 呼び出しの実データ形式で確認する（要検証）
- Hermes の DB：列名・WAL の `mode=ro` での読み取りは確認済み（2026-11-25 Manager）。残りは書き込み中の読み取り、`active`・`compacted` の意味、列の型（要検証）
- DB を移したときの入力元の引き継ぎ（`ct source adopt` か DB 内の識別か CT-DD-02 要検証）
- 管理役の会話から知識を作る経路、または発言中の知識 ID を型付き参照にする規則。どちらも無い間、`ct origin` は会話木の出所を返せない（CT-DD-05）
- 「今も正しいか」で呼ぶ Task Workspace の読み取り操作の選定
- 手がかり語の一覧（規則 v1）の妥当性。実運用で外れた問いから版を上げる
- 閾値の COS での妥当性：512 バイト・128,000／64,000 バイト（作者の設計値）、`index_max_bytes`・`max_attempts`・`retry_wait_minutes`・`--limit` の既定（提案値）。`ct build --dry-run` と実運用の計測で決める
- `learn` の日次の集計を `ct_summary` との和に変える影響（`learn` が当日の後半に締め出されないか）。実装時に確認する
- `schedule run` から `ct sync` を呼ぶ変更は launchd の登録内容を変えない範囲か（既存の `schedule` の実装を確認する）
- Hermes の context engine への接続（未検証）。本書は接続を薄い層に限り、差し替えられる形にしておく
- FTS5 による知識・会話木の検索への置き換え（Pi での FTS5 の有無の確認後）
- 会話後の要約が 0:00〜7:00 に日次の上限を使うと、朝の `learn` が減る。朝の `learn` 分を残す上限の分け方（例：`ct_summary` に日次の上限の一部だけを割り当てる）を実装時に決める
