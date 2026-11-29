# AIDD-118：普段のセッションに記憶のhookを設定する

- Status：DONE / Type：feature / 重さ：normal
- 依存：AIDD-117・114。AIDD-114とは同一ファイルを同時編集しない。
- 目的：COS以外のClaude Code・Codex・Piセッションにも、知識の受け渡しとメッセージごとのchat sync入口を設定できるようにする。
- 受け入れ条件：
  1. `cos hook install <claude|codex|pi> [--project-dir]`・`cos hook status`・`cos hook uninstall` で対象入口を設定・表示・解除できる。
  2. `cos setup` から設定を選べ、既存の個人設定の無関係な項目を保持し、追加した差分を解除できる。`cos status` は役割ごとの入口設定を表示する。
  3. 一時HOME・一時project・合成イベントで各agentの知識受け渡しと `cos chat sync`、3役割のview・地図・差分の既定値と設定による無効化を確認する。
- 入口設定：`~/.cos/config.toml` で全体用・project用・作業エージェントごとにview・地図・差分のオン／オフと地図件数を設定する。既定は全体用とproject用が全てオン、作業エージェントはviewのみ。地図は起動・再開・圧縮時に範囲内の最近の最大20件を渡し、ファイル化しない。Codex・Hermesはhook未使用時に起動プロンプトで代替する。
- 制約：この端末の実際のhook・個人設定・launchdを変更しない。実設定の切替はCOSオーケストレーターが別途オーナー承認後に実施。実DB・実ログ・実モデル・ネットワーク禁止。
- 承認：2026-11-29 オーナー指示をCOSオーケストレーター経由で受領。
- 結果：3エージェントのhook CLIと役割別view・地図・差分を統合。旧Claude hookとの互換を維持し全1213件成功。実設定・実agentは未検証。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-29 | 起票 → BACKLOG | Manager | AIDD-117・114の完了待ち |
| 2026-11-29 | BACKLOG → IN_PROGRESS | Manager | 依存待ちの間に可逆な設定操作を準備。実設定には未適用 |
| 2026-11-29 | IN_PROGRESS | Manager | CLI・setupを部分統合。Codex対応待ち |
| 2026-11-29 | IN_PROGRESS | Manager | オーナー承認により役割別view・地図・差分とstatus表示を追加 |
| 2026-11-29 | IN_PROGRESS → IN_REVIEW → DONE | Manager | Codex・役割別設定を統合、main全1213件成功 |
