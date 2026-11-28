# AIDD-093：会話木を Apple FM で要約する

- Status：DONE / Type：feature / 重さ：normal
- 依存：AIDD-092 の機能別設定
- 目的：会話木要約を既定 Apple FM とし、1件の失敗が後続を妨げないようにする
- 方針：schema で1行文字列、件別 timeout、失敗・timeout の該当1件のみ既定 luna に fallback。JSON 形の1行を拒否し Apple FM は日次上限対象外。`fm respond` 直接か `fm serve` は Manager が決める
- 確認：Mock の成功・失敗・timeout・fallback、全件確認。本番 ct build 数件は事前 backup・日次上限・承認境界を守り、実行役・時間・合否を記録
- 制約：今日の本番 learn 再試行禁止。hook・launchd 再登録禁止、従量課金禁止
- 所有範囲：初段は新規 `src/cos_memory/conversation/apple_fm.py` と対象テスト。build への接続・本番確認は AIDD-092 後
- 受け入れ条件：
  1. schema 1行・timeout・JSON形拒否と該当1件だけの fallback を Mock で確認
  2. 機能別設定・日次上限との接続と対象テストが成功
  3. 独立レビュー・全件確認と本番 ct build 数件の実行役・時間・合否を記録
- 初段：`fm respond` の単発呼出 adapter と Mock 対象10件成功（担当報告）。実 FM は未検証。build・件別 fallback・予算集計に接続。対象42件成功（担当報告）。独立レビュー重大指摘0件、全940件成功。本番 `ct build --limit 3` は3件成功・失敗0件・計11秒、全3件 apple-fm/fm/system。事前 backup `/Users/kikki/.cos-memory/backups/companion-20261128T115006Z.sqlite3`。各件 audit elapsed_ms は0で計測されず、後続へ記録

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [ ] バージョン更新（対象外：統合後に更新）
- [x] 統合確認
- [x] 届ける
- [x] 動作確認

## 延期した確認

実 FM は3件成功。各件の実行時間は audit elapsed_ms が0のため未計測（全体11秒）。`--model` 明示時は従来の Pi 経由で上限対象・直接 FM fallback なし。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | 起票 → BACKLOG | Manager | オーナー決定の会話木要約 |
| 2026-11-28 | BACKLOG → READY | Manager | 機能別設定と分離し初段範囲・受入条件を確定 |
| 2026-11-28 | READY → IN_PROGRESS | Manager | 純粋な FM adapter 初段を先行委任 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | build 接続返却・対象42件成功 |
| 2026-11-28 | IN_REVIEW → DONE | Manager | 独立レビュー重大指摘0件・全940件・本番3件成功 |
