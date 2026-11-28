# AIDD-105：記号で始まる会話要約を表示する

- Status：DONE
- Type：bugfix / 重さ：light
- Manager：Pi / Implementer：aidd_dev_mid / Reviewer：aidd_reviewer
- 依存：AIDD-093
- 目的：非JSONの通常要約が `[`・`{` で始まるだけで誤って拒否されないようにする。
- 非対象：実モデル・実ログ・本番DB・モデル品質評価。
- 変更可：`src/cos_memory/conversation/apple_fm.py`、関連 `tests/memory/test_ct_apple_fm_build.py`、`tests/memory/test_apple_fm_summary.py`。範囲外変更が必要なら報告。台帳・チケットはManagerのみ。
- 受け入れ条件：合成応答で記号始まりの通常要約を受け入れ、JSON構造・空文字等の既存失敗処理とfallbackを維持。対象テストと独立レビュー・バッチの全件確認を通す。
- 承認：2026-11-28 ユーザーが残課題対応を指示。

## 段階

- [x] 修正
- [x] 簡易確認
- [x] レビュー
- [x] 統合確認
- [x] 届ける

## 作業・検証の結果

合成の `[TODO]`・`{要点}` 始まりを受け入れ、有効JSON配列・空応答・不完全な `{bad` を拒否。対象23件成功（担当報告）。独立再レビュー重大指摘0件、全994件成功。

## 延期した確認

実モデル・本番DBでの確認は行わない。`{label} summary` と同じ形の不正brace応答は通常文と判別できず、受け入れ得る。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | BACKLOG → READY → IN_PROGRESS | Manager | ユーザー指示に基づき委任 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 対象10件成功 |
| 2026-11-28 | IN_REVIEW → IN_PROGRESS | Manager | 全件確認でJSON objectの誤受入を修正 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 対象23件成功 |
| 2026-11-28 | IN_REVIEW → DONE | Manager | 独立再レビュー重大指摘0件・全994件成功 |

## 完了判定

未完了。
