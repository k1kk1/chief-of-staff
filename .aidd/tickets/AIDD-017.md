# AIDD-017：P2 Drain 型テンプレート集約モジュール

- Status：DONE
- Type：feature
- 重さ：normal
- Manager：親セッション
- Implementer / Reviewer（別の担当）：Manager が割当
- 関連する仕様 / 依存するチケット：詳細設計 §6.2・§8.3・§13.2 AT-16、AIDD-011/012。AIDD-013 のテンプレート統合評価は本チケットの実装後に実施する（本チケットは AIDD-013 の作業完了を待たずに着手可能）
- 目的 / 現状と期待する動作：§8.3 に定める Drain 型集約を独立モジュールとして実装する。現在 `src/ai_companion/compress/template.py` がなく、反復する非構造化 `tool_result` 行を決定的にテンプレート化できない。
- 非対象：Triage・digest への統合、SQLite の `log_templates` への保存や migration、イベント JSONL のテンプレート化、LLM/provider 利用、実データ評価・品質閾値の変更。
- 変更可のファイル / 変更禁止のファイル：変更可 `src/ai_companion/compress/template.py`、`tests/test_template.py`、必要な場合のみ `src/ai_companion/compress/__init__.py`。変更禁止：AIDD-013 の所有範囲（特に `src/ai_companion/compress/triage.py`、mask/Triage 関連テスト、`scripts/fixtures/`）、DB・orchestrator・他のチケットおよび設計資料。
- 受け入れ条件：
  - `tool_result` 本文の行を空白で単語分割し、数値・16進・パス・日時を `<*>` に置換する決定的な集約 API を提供し、単語数と先頭2語による固定深さ分類、既存葉との一致率 0.5 以上の再利用・未満の新規作成を実装する。
  - 例外クラス名・エラーコード・`error_signature` の差異を保護し、一致率にかかわらず別テンプレートとして扱う。安全な例、出現数、保護差異を、`log_templates` 契約に対応づけ可能な結果として返す。
  - `AT-16 test_template_protected` を含む対象テストで通常一致・閾値境界・保護差異・空入力を確認し、イベント JSONL を集約対象にしない契約を確認する。
- 分割しない理由：受け入れ条件は3つで、1つの純粋な集約モジュールとその契約テストに収まる。
- 検証コマンド / 想定する結果 / 証拠の保存先：`PYTHONPATH=src python3 -m unittest tests.test_template` が成功。結果は本チケットに記録する。
- ユーザー承認が必要な判断 / 既存の承認：なし。§8.3 の閾値・分類・保護条件を変更する必要が出た場合は実装で確定せず Manager へ返す。

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [x] バージョン更新（P2 共通版 0.2.0 を確認）
- [x] 統合確認
- [x] 届ける
- [ ] 動作確認（対象外：CLI に GUI がなく、対象単体テストで代替）

## 作業・検証の結果

実装：`aggregate_tool_results` を追加し、固定深さ分類・0.5 類似度閾値・数値/16進/パス/日時の正規化・保護差異・DB へ保存可能な結果形を実装。イベントレコードは拒否し、tool_result payload のみを対象とする。

確認：通常一致、閾値、保護差異、空入力、イベント JSONL の拒否、DB 契約との対応を含む AT-16 対象テストを追加。合成5例の評価で API は5/5例で実行し、保護された類似エラーの false aggregation は0/2。独立レビューは MAJOR/BLOCKER 0 件（修正後の再レビュー通過）。`./scripts/check.sh` は462件成功。

## 延期した確認

- AIDD-013 の追加評価：本モジュールの統合評価を完了。A/B は13 assertion、合成5例の template API 実行は5/5、保護対象で false aggregation 0/2。C digest 事実再現・token volume・実データ評価は AIDD-013 側に未完了事項として記録。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| template protected signature | MAJOR/BLOCKER なし | §8.3 の保護差異を含む複数テンプレートの保存契約 | 修正を反映 | 独立再レビュー通過。バッチ統合確認462件成功 | 1 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-21 | BACKLOG → READY | 親 Manager | §8.3 に基づく独立実装チケットとして起票。AIDD-013 の未完了評価を依存先として明示 |
| 2026-11-21 | READY → IN_PROGRESS → IN_REVIEW → DONE | 親 Manager | 実装・対象テスト・独立レビュー・バッチ統合確認を確認。受入条件3件を満たし、MAJOR/BLOCKER なし |

## 完了判定

受け入れ条件：3件すべて確認済み。証拠：AT-16 対象テスト、合成5例、保護付き類似エラーで false aggregation 0/2、`./scripts/check.sh` 462件成功。独立レビュー MAJOR/BLOCKER 0 件、修正後の再レビュー通過。バージョンは P2 共通版 0.2.0 を確認。AIDD-013 の C digest 評価等は同チケットに継続。残るリスク：合成コーパスのみの評価であり、実データ品質を保証しない。
