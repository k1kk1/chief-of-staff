# AIDD-075：毎朝の学習を30件まで進める

- Status：DONE
- Type：feature
- 重さ：normal
- Manager：Pi
- Implementer / Reviewer：aidd_dev_mid / aidd_reviewer（別セッション）
- 目的：7:00 の定期 learn を1回30件にし、学習待ちを減らす
- 制約：従量課金なし。usage_limit は既存の停止処理。AIDD-074 と所有ファイルを分離
- 実装担当の変更可：`README.md`、`src/cos_memory/schedule.py`、`tests/memory/test_schedule.py`（必要な範囲のみ）。本番 plist・launchd は Manager が扱う
- 受け入れ条件：
  1. 登録 plist に `--limit 30`、時刻は7:00（plutil の出力を記録）
  2. 設定と台帳・資料を30件に同期し、コミット・push 済みで git status クリーン
- 承認：2026-11-27 オーナーが本番設定変更・push と A との並列を承認

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [ ] バージョン更新（対象外：設定・文書の変更のみの場合）
- [x] 統合確認
- [x] 届ける
- [x] 動作確認

## 作業・検証の結果

対象テスト16件成功、独立レビュー重大指摘0件。登録 plist と launchctl の双方で `--limit 30`、plist は Hour 7・Minute 0 を確認。設定と README 同期済み。

## 延期した確認

次の朝7時の実行結果は実運用で確認。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-27 | READY → IN_PROGRESS | Manager | オーナーが A と並列着手を承認 |
| 2026-11-27 | IN_PROGRESS → IN_REVIEW | Manager | 資料修正と対象テスト成功 |
| 2026-11-27 | IN_REVIEW → DONE | Manager | 7時30件登録、独立レビューと全742件成功 |

## 完了判定

登録済み設定・資料・独立レビューを確認。`./check.sh` 742件成功。朝7時の次回実行は未検証。push とクリーン確認は完了報告に記録。
