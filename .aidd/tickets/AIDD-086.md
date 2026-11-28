# AIDD-086：用途に応じたホストを選ぶ

- Status：READY / Type：feature / 重さ：normal
- 依存：AIDD-085
- 仕様：`docs/orchestrator/cos-command-detailed-design.md` §3・5・8（順2）
- 所有範囲：`src/cos_command/config.py` と関連テスト
- 目的：CLI・project・用途別・default の優先順でホストを選ぶ
- 制約：既定 orca、start/delegate 非対応組合せは起動前に拒否。外部作用なし
- 受け入れ条件：
  1. 優先順・未知値・用途不可を一時設定と表駆動 Mock で確認
  2. 既存設定互換を対象テストで確認
  3. 独立レビュー・`./check.sh` 成功、コミットし届ける

## 段階

- [ ] 計画
- [ ] 実装
- [ ] テスト
- [ ] レビュー
- [ ] バージョン更新
- [ ] 統合確認
- [ ] 届ける
- [ ] 動作確認

## 作業・検証の結果

未着手。

## 延期した確認

なし

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | BACKLOG → READY | Manager | 設計を受け実装順2として起票 |

## 完了判定

未完了。
