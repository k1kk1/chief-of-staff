# AIDD-102：共通agent設定の誤りを一貫して検出する

- Status：DONE
- Type：bugfix / 重さ：normal
- Manager：Pi / Implementer：aidd_dev_mid / Reviewer：aidd_reviewer
- 依存：AIDD-092
- 目的：`functions.default.agent` の未知IDをMemoryが黙って無視せず、cosと同様に設定エラーとして扱う。
- 非対象：利用者の実設定の変更、本番DB・実ログ・実モデル。
- 変更可：`src/cos_memory/function_select.py`、`tests/memory/test_function_select.py`、`tests/memory/test_harness.py`。台帳・チケットはManagerのみ。
- 受け入れ条件：
  1. 一時configの未知共通agentをMemoryとcosの双方が拒否する。
  2. 既知だが当該機能に未対応の共通agentは従来どおりスキップし、既存の設定優先順・モデル/effortを維持する。
  3. 旧 `[default]`・`[agents.<id>]`・`[review]` の互換を合成テストで確認し、独立レビュー・全件確認・コミットする。
- 検証：対象 unittest、バッチ後段 `./check.sh`。
- 承認：2026-11-28 ユーザーが残課題対応を指示。実設定や本番変更は含まない。

## 段階

- [x] 再現・原因特定
- [x] 修正
- [x] 回帰テスト
- [x] レビュー
- [x] バージョン更新
- [x] 統合確認
- [x] 届ける
- [x] 動作確認

## 作業・検証の結果

未知共通agentを設定エラーとし、既知でMemory非対応のagentは従来どおりスキップ。対象13件成功（担当報告）。依存チェック修正後、独立再レビュー重大指摘0件、全990件成功。

## 延期した確認

利用者の実設定での確認は行わない。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | BACKLOG → READY → IN_PROGRESS | Manager | ユーザー指示、既存コードに基づき委任 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 対象13件成功 |
| 2026-11-28 | IN_REVIEW → IN_PROGRESS | Manager | 全件で既存依存チェック1件失敗を修正 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 対象22件成功 |
| 2026-11-28 | IN_REVIEW → DONE | Manager | 再レビュー重大指摘0件・全990件成功 |

## 完了判定

未完了。
