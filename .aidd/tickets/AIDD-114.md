# AIDD-114：各エージェントで毎ターン記憶を受け取る

- Status：IN_PROGRESS / Type：feature / 重さ：normal
- 依存：AIDD-112・113・117。仕様：`docs/orchestrator/memory-v2.md` §6・§13 M2-4
- 目的：Pi・Claude Code・Codexにv2のviewを渡し、起動指示からindex.md依存を外す。
- 受け入れ条件：
  1. `cos start --print` がClaude Codeの `--settings` hook・`--mcp-config`、Piの `-e`、Codexの `-c` hook・MCPを各agentに付け、旧index.mdに依存しない。既存の個人設定は変更しない。
  2. 合成イベントでPi context先頭に対象sessionのviewが入り、Claude Code・Codexのhook出力は文字上限と差分反映を守る。空会話でも起動できる。
  3. オーケストレーターへの各メッセージで `cos chat sync` の全session差分取込を開始し、時間上限（目安2秒）で未処理を次回に残す。毎朝の定期実行でも取り込むことをMockと合成データで確認する。
- 制約：既存の個人設定と実hook・launchdの登録変更、実DB・実ログ・実モデル・ネットワークは禁止。起動ごとの引数で入口を与える。Piの偽イベントの実行方法は着手前に確定する。
- 承認：2026-11-29 オーナー承認済みv2仕様。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-29 | 起票 → BACKLOG | Manager | v2仕様 M2-4、木とMCP待ち |
| 2026-11-29 | BACKLOG → READY | Manager | AIDD-112・113・117を統合 |
| 2026-11-29 | READY → IN_PROGRESS | Manager | 子worktreeでhookと起動方法を計画 |
