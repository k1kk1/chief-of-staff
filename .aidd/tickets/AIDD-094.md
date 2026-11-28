# AIDD-094：Pi などの管理役会話を取り込む

- Status：IN_PROGRESS / Type：feature / 重さ：normal
- 目的：Pi などの管理役会話を既存の会話取込へ接続する
- 依存：AIDD-097。Pi の文書化済み JSONL session format を元に合成 fixture を作成し、実ログ形式は未確認とする
- 所有範囲：初段は新規 `src/cos_memory/conversation/pi_jsonl.py`・専用テストのみ。既存 ingest・CLI の接続は別段階
- 受け入れ条件：
  1. Pi 管理役の session を選択して user・assistant を既存会話木へ増分取込し、branch・重複・途中行を合成データで確認
  2. 既存 main と会話別入口の互換を Mock・一時DBで確認
  3. 独立レビュー・`./check.sh` 成功、コミットし届ける
- 初段：Pi セッション形式の reader を実装、合成テスト3件成功。実ログ未検証。管理役を特定できない session は自動で全件取り込まない。既存 ingest・入口接続は後段

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | 起票 → BACKLOG | Manager | オーナー依頼 |
| 2026-11-28 | BACKLOG → READY | Manager | 文書化済み形式と対象・初段所有範囲を確定 |
| 2026-11-28 | READY → IN_PROGRESS | Manager | reader 初段を委任 |
