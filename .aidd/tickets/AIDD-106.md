# AIDD-106：cosの各コマンドのhelpを表示する

- Status：IN_REVIEW
- Type：bugfix / 重さ：normal
- Manager：Pi / Implementer：aidd_dev_mid / Reviewer：aidd_reviewer
- 依存：AIDD-091
- 目的：`cos <command> --help` が各コマンドのhelpを表示し、公開入口に合うusageを表示する。
- 非対象：実ホスト操作・実DB・実ログ・実モデル・ネットワーク。
- 変更可：`src/cos_command/dispatcher.py`・`setup.py`、`src/cos_memory/cli.py`、`src/cos_orchestrator/__main__.py`・`start.py`・`setup.py`・`delegate.py`・`pi_task_return.py`、`tests/orchestrator/test_cos_command.py`・`test_cos_entry.py`、必要な既存parserの合成テスト。台帳・チケットはManagerのみ。
- 受け入れ条件：
  1. `cos --help` と `cos help` は従来の入口一覧を出し、`cos <command> --help` は該当CLIのhelpに委譲する。
  2. cos入口からの各parser helpのusageは対応する公開名を示し、既存CLIの直接利用時の名前・オプションを保つ。
  3. `knowledge reject`・`launch --`・引数と終了コードの既存委譲を合成テストで確認し、独立レビュー・全件確認・コミットする。
- 検証：対象 unittest、バッチ後段 `./check.sh`。
- 承認：2026-11-28 ユーザーが残課題対応を指示。本番変更は含まない。

## 段階

- [x] 再現・原因特定
- [x] 修正
- [x] 回帰テスト
- [ ] レビュー
- [ ] バージョン更新
- [ ] 統合確認
- [ ] 届ける
- [ ] 動作確認

## 作業・検証の結果

個別 help を各parserへ委譲し、公開入口名に対応するprogを設定。対象20件成功（担当報告）。`cos_command/setup.py` は既存progの維持のため変更。

## 延期した確認

実ホストや本番データの操作は行わない。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | BACKLOG → READY → IN_PROGRESS | Manager | ユーザー指示・既存コードを確認し委任 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 対象20件成功 |
| 2026-11-28 | IN_REVIEW → IN_PROGRESS | Manager | knowledge reject のusage名を修正 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 対象15件成功 |

## 完了判定

未完了。
