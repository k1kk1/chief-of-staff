# AIDD-121：取り込んだ会話を正しいprojectで開く

- Status：DONE / Type：bugfix / 重さ：normal
- 目的：各セッションのtitle・cwd・projectを正しく保存し、既存ログも再取込で修復できるようにする。
- 受け入れ条件：
  1. Pi・Claude Code・Codex・Hermesの合成ログでtitle・cwd・projectが正しい列へ入る。
  2. 誤保存された既存ログを、二重登録や本文・参照・知識の消失なしに再同期して修復する。
  3. project別のview・一覧・学習対象が合成DBで一致する。
- 制約：作業者は実DB・実ログ・設定・hook・launchd・モデル・ネットワークを使わない。実データの復旧はManagerが控えを取った後に行う。
- 承認：2026-11-29 オーナー指示をCOSオーケストレーター経由で受領。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-29 | 起票 → READY | Manager | 実運用でtitle・cwd・projectの列不一致を確認 |
| 2026-11-29 | READY → IN_PROGRESS | Manager | 子worktreeで合成修正 |
| 2026-11-29 | IN_PROGRESS → DONE | Manager | 独立レビュー後に実DB控え・復旧確認と再同期を実施 |
