# AIDD-057：`schedule status` で朝の自動 `learn` が動いたか失敗したかが分かる

- Status：READY
- Type：feature
- 重さ：normal
- Manager：Pi の親 Manager（`aidd-pi-manager-20261125`）
- Implementer / Reviewer（別の担当）：aidd_dev_mid / aidd_reviewer
- 関連する仕様 / 依存するチケット：詳細設計 §10.7 / AIDD-052
- 目的 / 現状と期待する動作：「前回の learn」は手動の `learn` も含み（`schedule.py` の `last_learn`）開始前に失敗した自動実行（設定エラー・ロック中・控えの失敗）は現れない → 自動実行の日時と終了コードを手動と分けて表示する
- 非対象：通知・DB の schema の変更・launchd の登録内容の変更
- 変更可のファイル / 変更禁止のファイル：変更可 `src/ai_companion/schedule.py`・`cli.py`・`tests/test_schedule.py`・詳細設計の該当文 / 変更禁止 `README.md`・`AGENTS.md`（`main` に別セッションの未コミット差分）
- 受け入れ条件：
  - `schedule run` の後の `schedule status` に自動実行の日時と終了コードが出る 手動の `learn` では変わらない
  - 控えの失敗（1）・設定エラー（2）・ロック中（3）で終わった `schedule run` も表示される
  - 一度も自動実行していないときは「記録なし」と出る
- 検証コマンド：`PYTHONPATH=src python3 -W ignore -m unittest discover -s tests -p test_schedule.py` 全件はバッチ後段
- 承認：2026-11-25 オーナー「作業自体はPiのマネージャーセッションが担当する手筈なのでチケット化」 push は未承認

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

未着手 根拠は 2026-11-25 の全体レビュー（launchd の `runs = 0` なのに手動の結果が「前回の learn」に表示された）

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-25 | 起票 → READY | Claude Code のレビューセッション | オーナー指示 |
