# AIDD-138：記憶が応答しなくても起動する

- Status：BACKLOG / Type：bugfix / 重さ：normal
- 目的：記憶の子プロセスが停止してもhook・入口から作業を続けられる。
- 受け入れ条件：
  1. 合成の停止子プロセスに期限を設け、子を回収して記憶なしで復帰する。
  2. 正常時のsync・view・hookを従来どおり実行できる。
- 根拠：`src/cos_memory/chat/entry.py` の子プロセスにtimeoutがないとの独立レビュー指摘。
- 制約：実HOME・DB・ログ・hook・launchd・モデル・ネットワーク禁止。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-30 | 起票 → BACKLOG | Manager | オーナーからレビュー指摘の起票を依頼 |
| 2026-11-30 | BACKLOG → IN_PROGRESS | Manager | 試験運用に向けて着手 |
| 2026-11-30 | IN_PROGRESS → BACKLOG | Manager | timeout時のsync進捗保証に段階的取込・transaction設計が必要。3秒一律の試作は未統合 |
