# AIDD-124：取り込んだ会話を学習できる

- Status：DONE / Type：bugfix / 重さ：normal
- 目的：同期済み会話の区間判定とprojectの対応を正し、定期learnで学習を進める。
- 受け入れ条件：
  1. 合成の複数source・再開ログで区間判定が正常に進み、異なる会話を混ぜない。
  2. 合成project設定下のOrca子worktreeを含む会話に、正しいprojectが付く。
  3. 対象テストと独立レビュー後、実DBを保全して定期実行の結果を確認する。
- 制約：作業者は実DB・実ログ・設定・hook・launchd・モデル・ネットワークを使わない。モデルの回答品質・validator拒否原因は検証対象外。
- 承認：2026-11-29 オーナー指示をCOSオーケストレーター経由で受領。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-29 | 起票 → IN_PROGRESS | Manager | 定期learnでsource混在44件とproject未付与を確認 |
| 2026-11-29 | IN_PROGRESS | Manager | 全1265件成功。23:42のkickstartは日次上限exit 4、候補125件・混在1件・メッセージなし2件。DB整合性正常 |
| 2026-11-30 | IN_PROGRESS → DONE | Manager | 複製DBでtool取込後のlearnを確認。5件中公開1件、修正後の別5件はno_learn5・failed0。全1294件成功。実DBへの再同期は未実施 |
