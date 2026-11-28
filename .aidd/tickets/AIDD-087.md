# AIDD-087：Orca で管理役と作業役を起動する

- Status：READY / Type：feature / 重さ：normal
- 依存：AIDD-086
- 仕様：`docs/orchestrator/cos-command-detailed-design.md` §4・8（順3）
- 所有範囲：`src/cos_command/hosts/`、`src/cos_orchestrator/start.py`、関連テスト
- 目的：既存 Orca 起動を host adapter に移し、既存の起動と名前付けを保つ
- 制約：結果不明時は自動再起動しない。テストで外部ホストを起動しない
- 受け入れ条件：
  1. launch・read・name 契約と既存の argv・rename 失敗を Mock で確認
  2. 結果不明時に再起動しないことと旧入口の回帰を確認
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

実ホストは明示承認がある場合のみ確認。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | BACKLOG → READY | Manager | 設計を受け実装順3として起票 |

## 完了判定

未完了。
