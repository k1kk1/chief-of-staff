# AIDD-069：知識が多い project でも補助スクリプトを使う

- Status：DONE
- Type：bugfix
- 重さ：normal
- Manager：Pi 親 Manager
- Implementer / Reviewer：aidd_dev_mid / aidd_reviewer
- 関連：`scripts/project_knowledge_context.py`・`scripts/project_knowledge_session.py`
- 目的：公開中の知識が2,000字を超えても両スクリプトを利用できるようにする
- 非対象：本番DBの変更・実モデルの呼出・他のフックや `start codex` の変更
- 変更可：上記2スクリプト・`src/ai_companion/distribute.py`・`tests/test_project_knowledge_scripts.py`（新規可）
- 変更禁止：その他のファイルと既存 `.cos/AGENTS.md` の差分
- 受け入れ条件：
  - 一時環境の公開知識が2,000字を超える場合に両スクリプトが失敗せず利用できることを自動テストで確認
  - 小さい入力とエラー時の既存の操作を回帰テストで確認
  - `distribute.generate` の既定の2,000字上限を維持し両スクリプトのみ明示的に選択することをテストで確認
- 検証：`PYTHONPATH=src python3 -m unittest tests.test_project_knowledge_scripts` とバッチ末尾の `./scripts/check.sh`
- 承認：2026-11-26 オーナーが2スクリプトの修正を承認

## 段階

- [x] 再現・原因特定
- [x] 修正
- [x] 回帰テスト
- [x] レビュー
- [ ] バージョン更新（対象外：独立した補助スクリプトの修正）
- [x] 統合確認
- [x] 届ける
- [x] 動作確認

## 作業・検証の結果

共通処理の2,000字上限を原因として特定し修正（f9ba35f・56e411e） 対象2テスト成功 一時環境で動作確認 `./scripts/check.sh` は730件成功（ResourceWarning あり）

## 延期した確認

本番DB・実モデルでの確認は対象外

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R1 | MAJOR | session のエラー経路テスト不足 | 56e411e で追加 | 再レビュー重大指摘0件 | 1 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-26 21:10 JST | 起票 → READY | Pi Manager | オーナーが修正を承認 |
| 2026-11-26 21:10 JST | READY → IN_PROGRESS | Pi Manager | 担当へ修正を委任 |
| 2026-11-26 | IN_PROGRESS → IN_REVIEW | Pi Manager | 修正と対象テストの返却を受領 |
| 2026-11-26 | IN_REVIEW → IN_PROGRESS | Pi Manager | session のエラー経路テストを追加 |
| 2026-11-26 | IN_PROGRESS → IN_REVIEW | Pi Manager | エラー経路テストの返却を受領 |
| 2026-11-26 | IN_REVIEW → DONE | Pi Manager | 独立再レビュー重大指摘0件 全730件成功 |
