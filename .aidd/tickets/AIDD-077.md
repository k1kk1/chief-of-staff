# AIDD-077：毎朝の会話木の要約件数を設定する

- Status：DONE
- Type：feature
- 重さ：normal
- Manager：Pi
- Implementer / Reviewer：aidd_dev_mid / aidd_reviewer（別セッション）
- 目的：定期実行の ct sync 要約上限を設定可能にし、本番では30件にする。既定は5件
- 制約：日次予算と利用上限の停止を維持、従量課金なし、定期実行を手動起動しない
- 補足：本番で観測された ValueError 1件は原因が明らかで小さい場合のみ修正し、そうでなければ既知の問題として記録する
- 変更可：`src/cos_memory/`、関連 `tests/memory/` と資料。台帳・チケット・本番設定は Manager のみ
- 受け入れ条件：
  1. 設定値が schedule run の ct sync に渡り、既定は5を保つことを Mock で確認し `./check.sh` 成功
  2. 本番 `~/.cos-memory/config.toml` で30件を確認。定期実行の手動起動はしない
  3. コミット・push 済み、git status クリーン
- 承認：2026-11-28 オーナーが着手・本番設定・push を指示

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

`[conversation].schedule_sync_limit` を追加、既定5・明示30の対象テスト43件、全749件成功。独立レビュー重大指摘0件。本番 `~/.cos-memory/config.toml` の設定を30とし設定読込で確認。ValueError 1件の原因は未特定、既知の問題として台帳に記録。

## 延期した確認

明朝7時の定期実行は実運用で確認。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | READY → IN_PROGRESS | Manager | オーナー依頼で着手 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 実装と対象43件成功 |
| 2026-11-28 | IN_REVIEW → DONE | Manager | レビュー重大指摘0件・全749件成功・本番設定30 |

## 完了判定

受け入れ条件1・2を確認。push と git status は完了報告に記録。翌朝7時の定期実行は未検証。
