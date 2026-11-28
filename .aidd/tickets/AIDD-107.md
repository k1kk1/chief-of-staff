# AIDD-107：起動結果が不明なとき確認を促す

- Status：DONE
- Type：bugfix / 重さ：normal
- Manager：Pi / Implementer：aidd_dev_mid / Reviewer：aidd_reviewer
- 依存：AIDD-087
- 目的：Task Workspace付き `cos delegate` で起動結果不明のとき、重複起動を避ける確認方法を案内する。
- 非対象：実Orca操作・実DB・実ログ・モデル・通信・既存予約やreceipt形式の変更。
- 変更可：`src/cos_orchestrator/delegate.py`、`tests/orchestrator/test_pi_workspace_delegation.py`。台帳・チケットはManagerのみ。
- 受け入れ条件：
  1. 合成Orcaが明示拒否なしで非0終了すると、元の出力・終了コードを保ち、結果不明と確認前の再試行禁止をstderrで案内する。
  2. pending予約を維持し、再実行しても起動呼出が重複しない。明示拒否と起動前失敗は従来どおり予約解除する。
  3. 成功時の出力・receipt形式は維持し、対象テスト・独立レビュー・全件確認・コミットを行う。
- 検証：対象 unittest、バッチ後段 `./check.sh`。
- 承認：2026-11-28 ユーザーが残課題対応を指示。本番操作は含まない。

## 段階

- [x] 再現・原因特定
- [x] 修正
- [x] 回帰テスト
- [x] レビュー
- [ ] バージョン更新（対象外：COS Memoryの版は変更しない）
- [x] 統合確認
- [x] 届ける
- [x] 動作確認

## 作業・検証の結果

明示拒否でない非0終了時に結果不明・確認前の再試行禁止・pending保持を案内。対象16件成功（担当報告）。独立レビュー重大指摘0件、全999件成功。

## 延期した確認

実Orca・実データでの動作確認は行わない。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | BACKLOG → READY → IN_PROGRESS | Manager | ユーザー指示・既存コードを確認し委任 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 対象16件成功 |
| 2026-11-28 | IN_REVIEW → DONE | Manager | 独立レビュー重大指摘0件・全999件成功 |

## 完了判定

未完了。
