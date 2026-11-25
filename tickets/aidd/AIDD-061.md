# AIDD-061：会話木・知識DB・原ログのどれを正本として読むかを基本設計で読める（基本設計）

- Status：WAITING_DIRECTOR
- Type：docs
- 重さ：normal
- Manager：Claude Code の親セッション（2026-11-25 Hermes から引き継ぎ）
- Implementer / Reviewer（別の担当）：aidd_dev_mid / aidd_reviewer
- 関連する仕様 / 依存するチケット：基本設計 v1.2 / AIDD-060 の DONE と CT-GAP-01〜04 へのオーナーの回答の後に READY
- 目的：後から変えると高くつく境界（構成・正本・責務・モデル入力）を決める
- 現状：木の構成の文書はなし 既存の `digests` は Triage で選んだ区間だけの要約で 会話の全期間を覆わない
- 非対象：SQL・閾値・関数・CLI の引数（062）・コードの変更
- 変更可のファイル / 変更禁止のファイル：変更可 `docs/cos-memory-conversation-tree-basic-design.md`（新規）・`docs/ai-companion-basic-design-v1.0.md`（新規文書への参照と要件の版 v1.6 への更新だけ）・`docs/cos-memory-conversation-tree-requirements.md`（質問の回答と 060 の MINOR R1〜R3・M1 の反映だけ） / 変更禁止 その他
- 受け入れ条件：
  - 下の設計判断 8件が CT-BD-01〜08 として採用案・理由・退けた案つきで載る（`grep -cE '^\| CT-BD-[0-9]{2} \|'` が8）
  - CT-FR-01〜10 がすべて設計判断のどれかに対応する（文書に現れる `CT-FR-[0-9]{2}` の種類が10）
  - 構成・データの流れ・障害時の動作の3節がある（`grep -cE '^## [0-9]+\. (構成|データの流れ|障害時の動作)'` が3）
- 検証コマンド：上の `grep` と `grep -oE 'CT-FR-[0-9]{2}' docs/cos-memory-conversation-tree-basic-design.md | sort -u | wc -l`
- ユーザー承認が必要な判断 / 既存の承認：CT-GAP-01〜04 の扱い（CT-GAP-05 は 2026-11-25 オーナー「その他進めて良いです」で許可）

## 決める設計判断

採用案は未決 方向は起票時の案

| ID | 判断 | 案 |
| --- | --- | --- |
| CT-BD-01 | 正本 | 会話は原ログ 知識は知識DB 作業状態は Task Workspace と実測 木・view・`index.md` は派生 |
| CT-BD-02 | 会話の単位 | 管理役の論理的な会話1本に連番 複数のセッションをどうつなぐかを決める |
| CT-BD-03 | 入力元の境界 | 会話を読む部分をアダプタにし Hermes がない環境でも木と知識が動く（NFR-01） |
| CT-BD-04 | 参照 | 知識ID＋版・タスクID・ログ範囲の型付き参照 古い版は「当時」と「現在」を区別して表示 |
| CT-BD-05 | 振り分け | 既定は会話木 深掘りは知識DB 判定は決定的な規則を先に使い 外れたら反対側も探す |
| CT-BD-06 | 要約の実行 | 既存の実行役と日次の上限を共用 短い発言は要約せず原文 未生成の範囲は「未要約」と表示 |
| CT-BD-07 | 書き手 | 木の書き手は1つ（既存の DB ロック） 作業セッションは返却を会話の1件として渡す |
| CT-BD-08 | 管理役への接続 | 共通の操作（view・展開・検索）を CLI で出し Hermes 等への接続は薄い層に分ける |

## 質問

管理役の会話木は 複数の project の会話を1本にまとめてよいか（CT-GAP-04）

- A（推奨）：1本にまとめ 読めるのは管理役だけ 作業セッションには渡さない 知識DBの project 境界は今のまま
- B（060 の文書の案）：project ごとに分け 現在の project の会話だけを読む

推奨の理由：管理役は `~/.cos` で project を横断して会話する B では全期間を覆えず（CT-FR-08）普段の会話で過去を辿れない

CT-GAP-01〜03 は 060 の推奨案で進める 異論があれば変更

- 01：Hermes の DB は読み取りだけ Hermes の実行・プラグインには依存しない
- 02：毎回渡すのは `index.md` だけ 要約の一覧は必要なときに読む
- 03：原ログは複製せず 会話が消えたら「元の発言なし」と表示

## 根拠

- Hermes の context engine は差し替え可能（`~/.hermes/hermes-agent` の `caafe5389a` `agent/context_engine.py` の `ContextEngine`）実際の接続は未検証
- 取込は `agent_kind` が codex・claude_code だけ（`src/ai_companion/store/schema.sql`）原ログの位置はバイト範囲で SQLite の会話には当てはまらない
- 知識の操作は一覧・追加・取り消しだけで検索の操作はない（`src/ai_companion/cli.py`）
- 並行する作業・矛盾・Git の競合は木では解決しない（Pi の調査）

## 段階

- [ ] 執筆
- [ ] 内容レビュー
- [ ] 同期確認

## 作業・検証の結果

未着手

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-25 | 起票 → BACKLOG | Claude Code の親 Manager | オーナー指示 AIDD-060 待ち |
| 2026-11-25 | BACKLOG → WAITING_DIRECTOR | Claude Code の親 Manager | 060 完了 CT-GAP-04 の回答待ち |
