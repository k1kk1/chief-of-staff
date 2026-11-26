# AIDD-071：定期実行のログを会話木の要約だけにする

- Status：DONE
- Type：bugfix
- 重さ：normal
- Manager：Pi 親 Manager
- Implementer / Reviewer：aidd_dev_mid / aidd_reviewer
- 関連：`ct sync`・`ct view`・`schedule run`
- 目的：同期時の view 出力を1行の要約にし定期実行ログの増加を抑える
- 非対象：本番DBと既存ログの消去・実モデル呼出・`.cos/` と `.aidd/tickets/COS-*.md` の変更
- 変更可：`src/cos_memory/cli.py`・`src/cos_memory/__init__.py`・`tests/memory/test_ct_e2e.py`・`tests/memory/test_schedule.py`
- 変更禁止：その他のファイル
- 受け入れ条件：
  - `ct sync` と `schedule run` 経由の出力に会話木本文がなく view 段階が1行の要約であることを自動テストで確認
  - `ct view` 単独の従来出力を回帰テストで確認
  - `./check.sh` が成功
- 検証：`PYTHONPATH=src python3 -m unittest tests.memory.test_ct_e2e tests.memory.test_schedule` とバッチ末尾の `./check.sh`
- 承認：2026-11-26 オーナーが修正・push を COS Orchestrator 経由で指示

## 段階

- [x] 再現・原因特定
- [x] 修正
- [x] 回帰テスト
- [x] レビュー
- [x] バージョン更新
- [x] 統合確認
- [x] 届ける
- [x] 動作確認

## 作業・検証の結果

同期の view を1行要約に修正（988e30d・3cf47f0） 対象18件・全731件成功（ResourceWarning あり） 版0.11.1 一時DB・Mock で schedule 経由の動作を確認 独立レビュー重大指摘0件

## 延期した確認

本番DB・既存ログ・実モデルでの確認は対象外

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-26 23:46 JST | 起票 → READY | Pi Manager | オーナーが修正を指示 |
| 2026-11-26 23:46 JST | READY → IN_PROGRESS | Pi Manager | 修正を委任 |
| 2026-11-26 | IN_PROGRESS → IN_REVIEW | Pi Manager | 修正と回帰テストの返却を受領 |
| 2026-11-26 | IN_REVIEW → DONE | Pi Manager | 独立レビュー重大指摘0件 全731件成功 |
