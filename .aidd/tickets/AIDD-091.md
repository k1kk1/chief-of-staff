# AIDD-091：どこからでも cos コマンドを使う

- Status：READY / Type：feature / 重さ：normal
- 依存：AIDD-085〜090
- 仕様：`docs/orchestrator/cos-command-detailed-design.md` §1・8（順7）
- 所有範囲：`bin/cos`、`pyproject.toml`、関連テスト・README
- 目的：実体パスから正しいリポジトリを見つける `bin/cos` と Python script entry を届ける
- 制約：旧 Python module・hook・launchd を変更しない。新規登録の入口は cos を使う
- 受け入れ条件：
  1. 一時環境と異なる cwd で `bin/cos --help` と script entry が動き引数・終了値を保つ
  2. 旧入口と全サブコマンドの Mock 統合テストが成功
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

実ホストと既存のフック・launchd 再登録は行わない。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | BACKLOG → READY | Manager | 設計を受け実装順7として起票 |

## 完了判定

未完了。
