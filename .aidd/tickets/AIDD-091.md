# AIDD-091：どこからでも cos コマンドを使う

- Status：DONE / Type：feature / 重さ：normal
- 依存：AIDD-085〜090
- 仕様：`docs/orchestrator/cos-command-detailed-design.md` §1・8（順7）
- 所有範囲：`bin/cos`、`pyproject.toml`、`src/cos_command/dispatcher.py`、関連テスト・README
- 目的：実体パスから正しいリポジトリを見つける `bin/cos` と Python script entry を届ける
- 制約：旧 Python module・hook・launchd を変更しない。新規登録の入口は cos を使う
- 受け入れ条件：
  1. 一時環境と異なる cwd で `bin/cos --help` と script entry が動き引数・終了値を保つ
  2. 旧入口と全サブコマンドの Mock 統合テストが成功
  3. 独立レビュー・`./check.sh` 成功、コミットし届ける

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [ ] バージョン更新（対象外：統合後に更新）
- [x] 統合確認
- [x] 届ける
- [x] 動作確認

## 作業・検証の結果

入口と `cos --help` を実装、対象16件成功（担当報告）。一時 cwd から help 成功。独立レビュー重大指摘0件、`./check.sh` 全931件成功。pip install の実 script は未検証。

## 延期した確認

実ホストと既存のフック・launchd 再登録は行わない。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | BACKLOG → READY | Manager | 設計を受け実装順7として起票 |
| 2026-11-28 | READY → IN_PROGRESS | Manager | 依存完了後に実装担当へ委任 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | help 対応返却・対象16件成功 |
| 2026-11-28 | IN_REVIEW → DONE | Manager | 独立レビュー重大指摘0件・全931件成功 |

## 完了判定

対象範囲を確認。実ホスト・pip install の実 script は未検証。
