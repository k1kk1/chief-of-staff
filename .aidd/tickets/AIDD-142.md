# AIDD-142：Piで導入済みの記憶コマンドを使う

- Status：BACKLOG / Type：bugfix / 重さ：normal
- 目的：Pi拡張がPATHの別Pythonに依存せず、導入したCOS Memoryを起動する。
- 受け入れ条件：
  1. 一時PATHで先頭のpython3を差し替えても導入済みの入口を使う。
  2. setup・Pi起動・hookの既存契約を合成テストで維持する。
- 根拠：`chat/cos-memory.ts` がPATHのpython3を使用し起動側の `sys.executable` と異なるとのレビュー指摘。
- 制約：実HOME・DB・ログ・設定・実Pi・ネットワーク禁止。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-30 | 起票 → BACKLOG | Manager | オーナーからレビュー指摘の起票を依頼 |
