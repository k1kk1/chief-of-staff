# AIDD-095：Apple FM を使って学習する

- Status：DONE / Type：feature / 重さ：normal
- 目的：Apple FM 単独の学習経路を追加し、既定の luna を維持する
- 制約：学習試行は本番 DB の複製のみ。Apple FM は日次トークン集計対象外。今日の本番 learn 再試行と従量課金は禁止
- 所有範囲：`src/cos_memory/review/`、`src/cos_memory/learn.py`・`cli.py`・`providers.py`、関連 tests/memory。ただし 094 所有の Pi reader・テストは除く
- 受け入れ条件：
  1. Apple FM 直接呼出の JSON schema・timeout・応答検証とエラーを Mock で確認し、luna 既定と既存互換を維持
  2. Apple FM 単独学習の上限対象外と監査を一時 DB の Mock で確認
  3. 独立レビュー・`./check.sh` と本番DB複製だけを使う試行、コミットし届ける

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [x] バージョン更新
- [x] 統合確認
- [x] 届ける
- [x] 動作確認

## 作業・検証の結果

直接 FM 学習と監査分離を実装、対象58件成功。独立レビュー重大指摘0件、全979件成功。複製DBで実FM試行は1件 ProviderError、20ms。合成入力の切分けで fm が schema を拒否したため、FM固有形式へ修正。合成1件は実FM成功、対象58件成功（担当報告）。独立再レビュー重大指摘0件、全982件成功。複製DB再試行は実FM応答あり・1件 validation 拒否・公開0件・6.85秒。実学習成功は未確認。本番DBへの learn は未実行。

## 延期した確認

実データによる学習成功は未検証。品質は実運用フィードバックで扱う。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | 起票 → BACKLOG | Manager | オーナー依頼 |
| 2026-11-28 | BACKLOG → READY | Manager | 受入条件・所有範囲を確定 |
| 2026-11-28 | READY → IN_PROGRESS | Manager | 実装担当へ委任 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 実装返却・対象58件成功 |
| 2026-11-28 | IN_REVIEW → IN_PROGRESS | Manager | 複製DB試行で実FMが schema を拒否 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | FM schema 修正・合成実FM成功 |
| 2026-11-28 | IN_REVIEW → IN_PROGRESS | Manager | 全982件中 fixture 配置の失敗1件を修正 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | fixture 配置修正・対象68件成功 |
| 2026-11-28 | IN_REVIEW → DONE | Manager | 独立再レビュー重大指摘0件・全982件・複製DB試行結果を記録 |
