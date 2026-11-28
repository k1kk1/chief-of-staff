# AIDD-088：端末・herdr・バックグラウンドでエージェントを起動する

- Status：READY / Type：feature / 重さ：normal
- 依存：AIDD-087
- 仕様：`docs/orchestrator/cos-command-detailed-design.md` §3・4・8（順4）
- 所有範囲：`src/cos_command/hosts/`、`src/cos_command/agents.py`、関連テスト
- 目的：herdr・here・background を既存 Orca と同じ host 操作で利用する
- 制約：実CLI引数を read-only help 等で確認し、未確認のものは接続しない。外部実起動は事前承認なしに行わない
- 受け入れ条件：
  1. 用途に対応する起動・読み取り・命名と未対応の拒否を Mock で確認
  2. agent CLI の入力・返却・失敗と結果不明時の重複起動回避をテスト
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

未確認のCLI接続は確認できるまで保留。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | BACKLOG → READY | Manager | 設計を受け実装順4として起票 |

## 完了判定

未完了。
