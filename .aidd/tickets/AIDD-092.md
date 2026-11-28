# AIDD-092：機能ごとに使う LLM を設定する

- Status：DONE / Type：feature / 重さ：normal
- 目的：`~/.cos/config.toml` で共通 default と learn・ct_summary・orchestrator・delegate の実行役を選ぶ
- 方針：既定 learn は pi/openai/gpt-6-luna、ct_summary は apple-fm、orchestrator・delegate は pi。既存 default/agents と Memory の旧 `[review]` を維持し、.cos 指定を優先。`.cos/config.example.toml` と `python3 -m cos_orchestrator setup` の機能別指定を同期する
- 制約：`src/cos_orchestrator` の設定読込変更は本件に限り許可。旧 CLI・既存設定を保護し、hook・launchd の再登録と従量課金は禁止
- 所有範囲：初段は新規設定解決モジュールとそのテストのみ。既存設定・setup・Memory への接続は AIDD-083 のレビュー後、担当範囲を確定して進める
- 受け入れ条件：
  1. 共通・機能別の優先順と既定、旧設定との互換を単体テストで確認
  2. setup の機能別指定と設定再読込を一時環境で確認
  3. 独立レビュー・`./check.sh` 成功、コミットし届ける
- 結果：`[functions.default]` を全機能の共通指定とし、既存 `[default]` は旧起動設定として維持。機能別設定・旧 setup 読込の対象47件成功（担当報告）。cos setup・起動・委任・learn へ接続。機能別設定だけの config も許容し、対象テスト成功（担当報告）。ct_summary の build 接続は AIDD-093。独立レビュー MAJOR 1（旧任意 agent ID 互換）。全927件中失敗1・エラー2（Memory 依存境界、旧起動テスト）。旧 agent 互換と Memory 依存境界を修正。対象54件・52件成功（担当報告）。独立再レビュー重大指摘0件、`./check.sh` 全931件成功。実モデル・本番DB は未検証

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [ ] バージョン更新（対象外：統合後に更新）
- [x] 統合確認
- [x] 届ける
- [x] 動作確認

## 延期した確認

ct_summary の build 接続・実モデルは AIDD-093。設定解決の Memory 側と cos 側の検証重複は台帳に記録。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | 起票 → BACKLOG | Manager | オーナー決定の機能別設定 |
| 2026-11-28 | BACKLOG → READY | Manager | 分割案・受入条件・初段所有範囲を確定 |
| 2026-11-28 | READY → IN_PROGRESS | Manager | 初段を実装担当へ委任 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 各実行側の設定接続返却 |
| 2026-11-28 | IN_REVIEW → IN_PROGRESS | Manager | 旧 agent 互換と全件確認失敗を修正 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 修正返却・対象テスト成功 |
| 2026-11-28 | IN_REVIEW → DONE | Manager | 独立再レビュー重大指摘0件・全931件成功 |
