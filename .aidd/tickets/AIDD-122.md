# AIDD-122：毎朝の定期実行で会話を同期する

- Status：DONE / Type：bugfix / 重さ：normal
- 目的：定期learnの前にv2の全セッション同期を開始し、未処理を次回へ残す。
- 受け入れ条件：
  1. 合成入力とMockでschedule runがchat syncを呼び、Pi・Claude Code・Codex・Hermesを取込む。
  2. 定期処理の呼出順・時間予算・失敗時の結果を確認し、既存の控えと日次上限を維持する。
  3. 対象テストでCLIと定期実行の同期・学習連携を確認する。
- 制約：作業者は実DB・実ログ・設定・hook・launchd・モデル・ネットワークを使わない。実kickstartはManagerが修正統合後に確認する。
- 承認：2026-11-29 オーナー指示をCOSオーケストレーター経由で受領。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-29 | 起票 → READY | Manager | 実行結果でv2全session同期の欠落を確認 |
| 2026-11-29 | READY → IN_PROGRESS | Manager | 子worktreeで合成修正 |
| 2026-11-29 | IN_PROGRESS → DONE | Manager | 独立レビュー・全件確認後、実kickstartで同期・learn実行とexit 0を確認。source混在はAIDD-124で対応 |
