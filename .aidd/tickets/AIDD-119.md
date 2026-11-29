# AIDD-119：廃止されたコマンドから代わりの手順へ進む

- Status：DONE / Type：feature / 重さ：normal
- 仕様：`docs/orchestrator/cos-scope-and-packs.md` §13 S-1
- 目的：廃止された `delegate`・`collect`・`verify`・`launch`・`hint` を実行した利用者に、現在の操作を案内する。
- 受け入れ条件：
  1. 各廃止コマンドは現在の代替手順を表示し、旧処理を実行しない。
  2. 既存の有効なコマンド・help・公開入口を維持する。
  3. 対象のCLIテストで案内・終了状態・既存コマンドを確認する。
- 制約：実hook・launchd・DB・ログ・モデル・ネットワークを使わない。他チケットと同一ファイルを同時編集しない。
- 承認：2026-11-29 オーナー指示をCOSオーケストレーター経由で受領。
- 結果：廃止5コマンドの代替案内を実装し、旧CLIテストと内部返却APIの検証を同期。main全1210件成功。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-29 | 起票 → READY | Manager | COS-015・017の仕様 S-1 |
| 2026-11-29 | READY → IN_PROGRESS | Manager | 子worktreeで実装 |
| 2026-11-29 | IN_PROGRESS → IN_REVIEW → DONE | Manager | 独立レビュー2周・修正、main全1210件成功 |
