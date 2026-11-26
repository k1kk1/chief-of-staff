# AIDD-057：`schedule status` で朝の自動 `learn` が動いたか失敗したかが分かる

- Status：DONE
- Type：feature
- 重さ：normal
- Manager：Pi の親 Manager（`aidd-pi-manager-20261125`）
- Implementer / Reviewer（別の担当）：aidd_dev_mid / aidd_reviewer
- 関連する仕様 / 依存するチケット：詳細設計 §10.7 / AIDD-052
- 目的 / 現状と期待する動作：「前回の learn」は手動の `learn` も含み（`schedule.py` の `last_learn`）開始前に失敗した自動実行（設定エラー・ロック中・控えの失敗）は現れない → 自動実行の日時と終了コードを手動と分けて表示する
- 非対象：通知・DB の schema の変更・launchd の登録内容の変更
- 変更可のファイル / 変更禁止のファイル：変更可 `src/cos_memory/schedule.py`・`cli.py`・`tests/memory/test_schedule.py`・詳細設計の該当文 / 変更禁止 `README.md`・`AGENTS.md`（`main` に別セッションの未コミット差分）
- 受け入れ条件：
  - `schedule run` の後の `schedule status` に自動実行の日時と終了コードが出る 手動の `learn` では変わらない
  - 控えの失敗（1）・設定エラー（2）・ロック中（3）で終わった `schedule run` も表示される
  - 一度も自動実行していないときは「記録なし」と出る
- 検証コマンド：`PYTHONPATH=src python3 -W ignore -m unittest discover -s tests -p test_schedule.py` 全件はバッチ後段
- 承認：2026-11-25 オーナー「作業自体はPiのマネージャーセッションが担当する手筈なのでチケット化」 push は未承認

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

実装 `77c09d0`・版更新 `8b5fc7f`（0.9.3）対象テスト14件・統合665件成功 CLI help 起動成功。独立レビュー BLOCKER・MAJOR 0件。成果物は `main` に統合済み（2026-11-25 統合後671件成功 別セッションの未コミット差分込み）。launchd 初回実行と本番 DB は未検証。状態ファイルに書き込めない場合は記録できず stderr に診断を出す。版更新の worker_done は Orca の本人確認不一致で拒否され、コミット内容を Manager が確認した。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-25 | 起票 → READY | Claude Code のレビューセッション | オーナー指示 |
| 2026-11-25 | READY → IN_PROGRESS | Pi 親 Manager | 実装を委任 |
| 2026-11-25 | IN_PROGRESS → IN_REVIEW | Pi 親 Manager | 実装と対象テストの返却を受領 |
| 2026-11-25 | IN_REVIEW → DONE | Pi 親 Manager | 独立レビュー・統合確認・独立 worktree への提供を完了 |
