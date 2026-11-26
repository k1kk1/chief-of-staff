# AIDD-018：P2 Triage から digest・judge job までを接続

- Status：DONE
- Type：feature
- 重さ：normal
- Manager：親セッション
- Implementer / Reviewer（別の担当）：Manager が割当
- 関連する仕様 / 依存するチケット：要件 §4.2.1・§6.2・§8・AT-06/07/14/17/18、基本設計 §4.3・§6.3・§8.3〜8.4、詳細設計 §6.2・§7.2〜7.3・§8.4〜8.5・§11・§13.1〜13.2、AIDD-011/012/013/017。AIDD-013 の Triage・mask 契約と AIDD-017 の template API を利用する。AIDD-013 の完了判定を待たず実装可能だが、評価結果は同チケットの C digest 項目へ返す。
- 目的 / 現状と期待する動作：永続化済み safe events から決定論的に区切りを抽出し、Triage 候補を基本設計 §6.3 の safe digest に変換して `digests` と `judge` review job に冪等保存する。現状は Triage と template 集約 API、DB 表はあるが、digest 組立・保存・`triage` 実行経路がない。
- 非対象：Provider/LLM 接続・judge 実行、FTS5 novelty 検索の導入、実ログの読込・追加採取、閾値や評価の合格基準の変更、P3 知識管理。novelty が未提供の場合は推測で成立扱いにしない。
- 変更可のファイル / 変更禁止のファイル：変更可 `src/cos_memory/compress/digest.py`（新規）、`src/cos_memory/store/digests.py`（新規）、`src/cos_memory/store/schema.sql`、`src/cos_memory/store/migrate.py`、`src/cos_memory/cli.py`、`src/cos_memory/compress/__init__.py`（必要時）、`tests/memory/test_digest.py`（新規）、`tests/memory/test_cli.py`、`tests/memory/test_mask_triage.py`、`tests/memory/test_store.py`、`tests/memory/fixture_tools/evaluate_triage.py`、本チケット。変更禁止：`src/cos_memory/normalize/`、`src/cos_memory/compress/mask.py`・`triage.py`・`template.py`、`src/cos_memory/store/review_jobs.py`、既存 fixture のラベル、設計資料、他チケット。
- 受け入れ条件：
  - 決定論的に Codex の `turn_start`〜`turn_end`、Claude Code の user-message 境界を扱い、閉じていない区切りは仕様の閉鎖条件なしに確定しない。区切り内の cwd は無い値を直前値から引き継ぎ、セッション project と異なる許可 project または許可外へ解決される区切りは `cross_project` として digest 化しない。
  - safe payload のみから §8.5 の `goal`・`attempts`・`outcome`・`key_correction`・`failures`・`reusable_learning`・`evidence_refs`・`missing_context` を生成し、4,000文字上限・切り詰め規則を適用する。イベント範囲と policy version 由来の digest ID、triage score/reasons を `digests` に保存し、候補には同一トランザクションで idempotency key 付き `judge` job を作る。候補・skip の判定を policy version とイベント範囲で一意化した `triage_decisions` に記録する加算 migration を追加し、既存 v2 DB とデータを保全して再実行で重複しない。対象外 project・原ログ本文・側ファイルを読まず、LLM を呼ばない。
  - `triage` コマンドを追加し、既存の CLI 契約に沿って DB 書込みロック下で未処理区切りを処理する。対象テストで digest 契約・切り詰め・unknown/interrupted・訂正・参照・project 分離・冪等性・空入力を確認し、合成コーパス評価器に C の重要事実再現結果を接続する。閾値は設定せず、ケース別の再現・誤スキップ・誤候補を報告する。
- 分割しない理由：区切り処理から digest/job の同一トランザクション保存・CLI 実行・C 評価までが一つの end-to-end 契約であり、分けると安全境界と再現評価の確認が分断される。
- 検証コマンド / 想定する結果 / 証拠の保存先：`PYTHONPATH=src python3 -m unittest tests.memory.test_digest tests.memory.test_cli tests.memory.test_mask_triage tests.memory.test_store` が成功。既存 v2 DB の migration と既存データ維持も対象テストで確認する。`PYTHONPATH=src python3 tests/memory/fixture_tools/evaluate_triage.py` で C の digest 事実再現・誤スキップ・誤候補をケース ID 付きで出力し、本チケットと AIDD-013 に記録する。実データ評価・token volume は主張しない。フルテストはバッチ後段。
- ユーザー承認が必要な判断 / 既存の承認：既存の §8.4/§8.5 と合成コーパスの範囲内では不要。上位仕様の閾値、保存形式、project 共有境界を変える必要があれば WAITING_DIRECTOR 相当の判断事項として Manager へ戻す。

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [x] バージョン更新（P2 共通版 0.2.0 を確認）
- [x] 統合確認
- [x] 届ける（main のコミット済み作業ツリー）
- [ ] 動作確認（対象外：CLI に GUI がなく、固定 fixture と一時 DB の動作確認で代替）

## 作業・検証の結果

実装済み。`triage` CLI、safe event の区切り評価・digest 組立、v2→v3 加算 migration、`triage_decisions`・digest・judge job の同一トランザクション冪等保存を追加した。Claude の末尾区切りは30分無更新または同一 pane の herdr `idle`/`done` hint がある場合に限り閉じる。LLM・raw log・side file は参照しない。

初回実装確認：`PYTHONPATH=src python3 -m unittest tests.memory.test_digest tests.memory.test_cli tests.memory.test_mask_triage tests.memory.test_store` は68件成功。P2 共通版 `0.2.0` を確認。

再評価・統合確認：C view 分離と同一 segment の一意 call/result 対応を加えた後、対象テスト18件成功。独立再レビュー MAJOR/BLOCKER 0件。`./check.sh` は475件成功。

C評価（novelty=false）：C view を候補 digest と生成 mask/template view に分離。候補 digest は閉じた3ケースで7/7 assertion、false skip 0/3、false candidate 0/1。同一 segment・同一 call_id の一意な result 対応を評価し、曖昧な ID は unknown とする。生成 view のDB保存・再読込は未測定。Claude `single_correction` は訂正を含む末尾区切りが未閉鎖のため未測定で、segmentをまたぐ failure/correction/retry の評価も未実施。詳細は AIDD-013 の C 評価記録。

残り条件の解消（2026-11-21）

- Claude `single_correction`：詳細設計 §8.4 の閉鎖条件（30分無更新か herdr `done`/`idle`）を満たした想定で `close_unfinished=True` により評価 出力に「想定であり観測ではない」と明記
- `single_correction` の結果：再現 1/3 未再現は「command change」と digest 契約上観測不能な「failure then success」
- C 全体：候補 digest 8/10・false skip 0/3（`single_correction` は分母外）・false candidate 0/1・未測定の候補ケースなし 閾値は設定しない
- segment 横断の整合：`tests/memory/test_digest.py` に別 segment の call/result を対応付けず `[result=unknown]`・`error_resolved` と跨ぎ昇格なしを検証するテストを追加 src の修正は不要（§8.5 どおり）
- 対象テスト：`tests.memory.test_digest` 11件・`tests.memory.test_mask_triage` 18件成功（評価器の期待値を新しい集計へ更新）
- template view の保存・再読込：AIDD-013 で確認済み mask view は保存先が仕様にないため未実施（AIDD-013 の Q1）

## 延期した確認

- 実際の herdr `done`/`idle` とタイムアウトの経路での `single_correction`：未評価（閉鎖は想定）
- 評価器の note の修正（MINOR 後回し）：`missing_context is true under close_unfinished` の記述が実値 false と食い違い テストでも同値は未固定
- 実データ評価・token volume は実ログ/provider 利用なしのため未測定。数値閾値は設定しない。
- 届ける段階は Manager のバッチ後段。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| digest 上限 | MAJOR（初回レビュー） | シリアライズ後の digest 上限を超える入力 | サイズ上限を修正 | 2周目で MAJOR/BLOCKER なし | 1 |
| eval note | MINOR | `tests/memory/fixture_tools/evaluate_triage.py:293-294` の note と `missing_context` の実値の食い違い §8.5 は未閉鎖時のみ true のため仕様違反ではない | 恒久ルールにより後回し | 2026-11-21 バッチで BLOCKER/MAJOR 0件 | 0 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-21 | BACKLOG → READY | 親 Manager | AIDD-013 の未測定 C digest 評価を実装可能な範囲へ切り出し、所有範囲・依存・受入条件・確認方法を確定 |
| 2026-11-21 | READY → IN_REVIEW | Implementer | triage/digest/store/CLI と対象テストを実装。C評価と68件の対象テストを返却 |
| 2026-11-21 | IN_REVIEW 継続 | Implementer | C view を分離して再評価し、候補digest 7/7、false skip 0/3・false candidate 0/1。同一segmentの一意 call/result 対応・曖昧ID unknown を評価。Claude単一区切り、segment横断、DB保存・再読込は未測定 |
| 2026-11-21 | IN_REVIEW 維持 | Manager | `single_correction` と segment 横断を評価済み 残りは mask view の保存先（AIDD-013 の Q1） |
| 2026-11-21 | IN_REVIEW → DONE | Manager | AIDD-013 の Q1 の回答（mask view は都度生成） |

## 完了判定

**DONE（2026-11-21）AIDD-013 の Q1 の回答で mask view は都度生成と確定し 残り条件を解消**

達成

- 受け入れ条件①〜③：区切り・project guard・digest 契約・冪等保存・`triage` CLI・C 評価器の接続を確認済み（前回までの記録のとおり）
- Claude `single_correction`：閉鎖の想定で測定済み 再現 1/3
- segment 横断の整合：対象テストで確認
- 統合確認：`./check.sh` 478件成功
- 独立レビュー：BLOCKER/MAJOR 0件 MINOR 2件は後回し
- mask view：保存対象外（AIDD-013 の Q1 の回答） 永続化は `digests.safe_digest` と `log_templates` で確認済み

未確認

- 実際の herdr 合図・タイムアウトでの閉鎖
- token volume・実データ評価（合成コーパスに限る）
