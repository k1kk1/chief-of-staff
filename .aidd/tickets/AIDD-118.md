# AIDD-118：普段のセッションに記憶のhookを設定する

- Status：IN_PROGRESS / Type：feature / 重さ：normal
- 依存：AIDD-117・114。AIDD-114とは同一ファイルを同時編集しない。
- 目的：COS以外のClaude Code・Codex・Piセッションにも、知識の受け渡しとメッセージごとのchat sync入口を設定できるようにする。
- 受け入れ条件：
  1. `cos hook install <claude|codex|pi> [--project-dir]`・`cos hook status`・`cos hook uninstall` で対象入口を設定・表示・解除できる。
  2. `cos setup` から設定を選べ、既存の個人設定の無関係な項目を保持し、追加した差分を解除できる。
  3. 一時HOME・一時project・合成イベントで各agentの知識受け渡しとメッセージごとの `cos chat sync` を確認する。
- 制約：この端末の実際のhook・個人設定・launchdを変更しない。実設定の切替はCOSオーケストレーターが別途オーナー承認後に実施。実DB・実ログ・実モデル・ネットワーク禁止。
- 承認：2026-11-29 オーナー指示をCOSオーケストレーター経由で受領。
- 進捗：Pi・Claude用CLIとsetup導線を部分統合。旧Claude hookとの互換を維持し全1181件成功。Codex・実設定は未検証。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-29 | 起票 → BACKLOG | Manager | AIDD-117・114の完了待ち |
| 2026-11-29 | BACKLOG → IN_PROGRESS | Manager | 依存待ちの間に可逆な設定操作を準備。実設定には未適用 |
| 2026-11-29 | IN_PROGRESS | Manager | CLI・setupを部分統合。Codex対応待ち |
