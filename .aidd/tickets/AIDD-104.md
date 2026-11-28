# AIDD-104：Orcaの読取失敗を一貫して知らせる

- Status：DONE
- Type：bugfix / 重さ：light
- Manager：Pi / Implementer：aidd_dev_mid / Reviewer：aidd_reviewer
- 依存：AIDD-087
- 目的：Orca adapter の read で OS エラーも既存の HostError として利用者へ伝える。
- 非対象：実Orca操作、実データ・実ログ・モデル・外部通信。
- 変更可：`src/cos_command/hosts/orca.py`、関連 `tests/orchestrator/` のOrca adapterテスト。台帳・チケットはManagerのみ。
- 受け入れ条件：Mock の OSError が HostError として報告され、正常系・既存エラー系を保つ。対象テストと独立レビュー・バッチの全件確認を通す。
- 承認：2026-11-28 ユーザーが残課題対応を指示。

## 段階

- [x] 修正
- [x] 簡易確認
- [x] レビュー
- [x] 統合確認
- [x] 届ける

## 作業・検証の結果

OrcaAdapter.read の subprocess OSError を原因例外付き HostError に変換。対象12件成功（担当報告）。独立レビュー重大指摘0件、全994件成功。

## 延期した確認

実Orca操作は行わない。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | BACKLOG → READY → IN_PROGRESS | Manager | ユーザー指示に基づき委任 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 対象12件成功 |
| 2026-11-28 | IN_REVIEW → DONE | Manager | 独立レビュー重大指摘0件・全994件成功 |

## 完了判定

未完了。
