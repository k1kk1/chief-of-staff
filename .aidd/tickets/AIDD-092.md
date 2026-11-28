# AIDD-092：機能ごとに使う LLM を設定する

- Status：BACKLOG / Type：feature / 重さ：normal
- 目的：`~/.cos/config.toml` で共通 default と learn・ct_summary・orchestrator・delegate の実行役を選ぶ
- 方針：既定 learn は pi/openai/gpt-6-luna、ct_summary は apple-fm、orchestrator・delegate は pi。既存 default/agents と Memory の旧 `[review]` を維持し、.cos 指定を優先。`.cos/config.example.toml` と `python3 -m cos_orchestrator setup` の機能別指定を同期する
- 制約：`src/cos_orchestrator` の設定読込変更は本件に限り許可。旧 CLI・既存設定を保護し、hook・launchd の再登録と従量課金は禁止
- 次：依存と所有ファイルを特定し、受入条件・対象テストを確定して READY 化

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | 起票 → BACKLOG | Manager | オーナー決定の機能別設定 |
