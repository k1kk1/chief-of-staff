# AIDD-116：会話の木の枝から知識を学ぶ

- Status：DONE / Type：feature / 重さ：normal
- 依存：AIDD-111・112。仕様：`docs/orchestrator/memory-v2.md` §6・§13 M2-6
- 目的：digestを作らず、viewと共用する木の枝をlearn入力として使う。
- 受け入れ条件：
  1. 合成logの指定区間を、欠落・重複なく枝ごとに4000字以内で取り出す。
  2. Mock learnで作成した知識にlogと区間の由来が記録される。
  3. digest生成を呼ばず、畳むときに保存した要約を再利用する。
- 制約：実DB・実ログ・実モデル・ネットワークは禁止。schemaの共有変更はAIDD-115と所有を調整する。
- 承認：2026-11-29 オーナー承認済みv2仕様。
- 結果：木の区間・triage・知識とskill公開・由来を接続。遅着時の由来移動と保全を合成確認し、mainで全1127件成功。実DB・実ログ・実モデルは未検証。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-29 | 起票 → BACKLOG | Manager | v2仕様 M2-6、取込と木待ち |
| 2026-11-29 | BACKLOG → READY | Manager | AIDD-111・112をmainへ統合 |
| 2026-11-29 | READY → IN_PROGRESS | Manager | 子worktreeで移行互換と実装範囲を計画 |
| 2026-11-29 | IN_PROGRESS → IN_REVIEW → DONE | Manager | 独立レビュー2周・修正、main全1127件成功 |
