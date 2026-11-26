# AIDD-041：レビュー応答の検証

- Status：取り下げ
- Type：feature
- 重さ：normal
- Implementer / Reviewer：aidd_dev_mid / aidd_reviewer（別 worker）
- 目的：モデルの構造化応答を知識候補として扱う前に検証
- 関連：詳細設計 §10.3 知識保存・レビュー実行
- 非対象：外部通信 実データへのモデル適用 global 安全判定
- 受け入れ条件：確定済み応答契約の型・必須項目・入力上限・scope・根拠形式を検証
- 検証方針：オーナー指示により完成まで統合テスト禁止 単体・Mock 自動テストのみ許可

## 段階

- [x] 計画
- [x] 実装
- [ ] テスト
- [x] レビュー
- [ ] バージョン更新（対象外：内部モジュール追加）
- [ ] 統合確認（完成まで延期：オーナー指示）
- [ ] 届ける
- [ ] 動作確認

## 作業・検証の結果

- `src/ai_companion/review/validate.py`：構造化応答の検証器を追加
- `skill_patch` の必須 target ID を修正 独立再レビュー `ctx_6f6869be676a` は BLOCKER 0件・MAJOR 0件
- 構文確認は実装担当が成功を報告 テストは未実施
- 呼出側による DB の digest 所属照合・再秘匿化・global 隔離は必要
- 未完：review orchestrator と保存処理への接続 実際の応答動作確認

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-24 | 新規 → IN_PROGRESS | Manager | 応答検証器を実装し独立再レビュー 接続は未完 |
| 2026-11-24 | IN_PROGRESS → 取り下げ | Manager | 残りを 042 へ統合 実装は継続して使用 |
