# AIDD-099：会話木要約の処理時間を確認する

- Status：DONE
- Type：bugfix / 重さ：normal
- Manager：Pi / Implementer：aidd_dev_mid / Reviewer：aidd_reviewer
- 依存：AIDD-093
- 目的：会話木要約の各件の audit elapsed_ms が0になる問題を修正し、実際の経過時間を記録する。
- 非対象：本番DB・実FM呼出・ログ実物・モデル品質の評価。
- 変更可：`src/cos_memory/conversation/build.py` と対象テスト。台帳・チケットはManagerのみ。
- 受け入れ条件：
  1. 合成時計と Mock provider で成功・失敗の監査へ正しい件別 elapsed_ms が記録される。
  2. 既存の会話木要約・監査の対象テストが成功する。
  3. 独立レビュー後、全件確認を実施しコミットする。
- 検証：対象 unittest、バッチ後段 `./check.sh`。
- 承認：2026-11-28 ユーザーが残課題対応を指示。本番変更・課金は含まない。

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

単調時計で provider 呼出の成功と例外の件別時間を記録。対象19件成功（担当報告）。独立再レビュー重大指摘0件、全985件成功。形式不正の要約は従来どおり監査行を追加しない。

## 延期した確認

本番での再計測は行わない。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | BACKLOG → READY → IN_PROGRESS | Manager | ユーザー指示・作業担当へ委任 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 対象18件成功 |
| 2026-11-28 | IN_REVIEW → IN_PROGRESS | Manager | usage limit 時の監査時間欠落を修正 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 対象19件成功 |
| 2026-11-28 | IN_REVIEW → DONE | Manager | 再レビュー重大指摘0件・全985件成功 |

## 完了判定

未完了。
