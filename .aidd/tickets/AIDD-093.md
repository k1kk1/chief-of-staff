# AIDD-093：会話木を Apple FM で要約する

- Status：BACKLOG / Type：feature / 重さ：normal
- 依存：AIDD-092 の機能別設定
- 目的：会話木要約を既定 Apple FM とし、1件の失敗が後続を妨げないようにする
- 方針：schema で1行文字列、件別 timeout、失敗・timeout の該当1件のみ既定 luna に fallback。JSON 形の1行を拒否し Apple FM は日次上限対象外。`fm respond` 直接か `fm serve` は Manager が決める
- 確認：Mock の成功・失敗・timeout・fallback、全件確認。本番 ct build 数件は事前 backup・日次上限・承認境界を守り、実行役・時間・合否を記録
- 制約：今日の本番 learn 再試行禁止。hook・launchd 再登録禁止、従量課金禁止
- 次：設計と所有範囲を確定し、受入条件を3つ以内にまとめて READY 化

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | 起票 → BACKLOG | Manager | オーナー決定の会話木要約 |
