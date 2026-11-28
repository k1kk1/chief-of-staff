# AIDD-094：Pi などの管理役会話を取り込む

- Status：DONE / Type：feature / 重さ：normal
- 目的：Pi などの管理役会話を既存の会話取込へ接続する
- 依存：AIDD-097。Pi の文書化済み JSONL session format を元に合成 fixture を作成し、実ログ形式は未確認とする
- 所有範囲：初段は新規 `src/cos_memory/conversation/pi_jsonl.py`・専用テストのみ。既存 ingest・CLI の接続は別段階
- 受け入れ条件：
  1. Pi 管理役の session を選択して user・assistant を既存会話木へ増分取込し、branch・重複・途中行を合成データで確認
  2. 既存 main と会話別入口の互換を Mock・一時DBで確認
  3. 独立レビュー・`./check.sh` 成功、コミットし届ける
- Pi reader と `ct ingest --pi-session PATH [--conversation ID]` を接続。対象8件成功（担当報告）。自動発見・自動同期は未対応。実ログ未検証

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [x] バージョン更新
- [x] 統合確認
- [x] 届ける
- [x] 動作確認

## 作業・検証の結果

独立再レビュー重大指摘0件、`./check.sh` 全982件成功。明示 session の合成取込を確認。

## 延期した確認

実ログ・自動発見・自動同期は未検証。分岐の複数 leaf は明示指定が必要、既取込後の枝切替は拒否。prefix検証は O(file size)。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | 起票 → BACKLOG | Manager | オーナー依頼 |
| 2026-11-28 | BACKLOG → READY | Manager | 文書化済み形式と対象・初段所有範囲を確定 |
| 2026-11-28 | READY → IN_PROGRESS | Manager | reader 初段を委任 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | CLI 接続返却・対象8件成功 |
| 2026-11-28 | IN_REVIEW → IN_PROGRESS | Manager | 更新検知と分岐の重大指摘2件を修正 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 修正返却・対象11件成功 |
| 2026-11-28 | IN_REVIEW → DONE | Manager | 独立再レビュー重大指摘0件・全982件成功 |
