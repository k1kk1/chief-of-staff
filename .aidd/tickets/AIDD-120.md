# AIDD-120：委任先の作業フォルダから記憶をたどる

- Status：DONE / Type：feature / 重さ：normal
- 仕様：`docs/orchestrator/cos-scope-and-packs.md` §13 S-4
- 目的：委任とワーカーの会話を作業フォルダのcwdで結び、記憶から参照先をたどれるようにする。
- 受け入れ条件：
  1. 合成ログの委任とワーカーを作業フォルダで対応付け、双方から参照できる。
  2. 複数候補・不一致は推測で結ばず未リンクとして残す。
  3. `cos chat sync` の合成テストで既存の参照・project分離・未リンクを確認する。
- 制約：`refs` のschemaを変更しない。実hook・launchd・DB・ログ・モデル・ネットワークを使わない。他チケットと同一ファイルを同時編集しない。
- 承認：2026-11-29 オーナー指示をCOSオーケストレーター経由で受領。
- 結果：委任専用作業フォルダから複数sessionと返却を対応付ける。独立レビューと修正後、main全1210件成功。実ログ・DBは未検証。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-29 | 起票 → READY | Manager | COS-015・017の仕様 S-4 |
| 2026-11-29 | READY → IN_PROGRESS | Manager | 子worktreeで実装 |
| 2026-11-29 | IN_PROGRESS → IN_REVIEW → DONE | Manager | 独立レビュー2周・修正、main全1210件成功 |
