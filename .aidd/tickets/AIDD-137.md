# AIDD-137：上限時に別モデルでManagerを再開する

- Status：DONE / Type：feature / 重さ：light
- 目的：既定モデルの上限時にPi Managerを別モデルで起動し、台帳から引き継げる。
- 受け入れ条件：
  1. `.aidd/scripts/pi-manager.sh --model <provider/model>` が指定モデルをOrcaへ渡し、既定モデルも維持する。
  2. 代替モデルがタブ名から分かり、指示文と既存の名前重複回避は維持する。
  3. Mockのみで引数・名前・失敗時副作用を確認し、Claudeで再開する手順を1行記載する。
- 制約：実Orca Managerの新規起動・実HOME設定・モデル・ネットワーク禁止。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-30 | 起票 → IN_PROGRESS | Manager | オーナー承認による上限時の引き継ぎ手段 |
| 2026-11-30 | IN_PROGRESS → DONE | Manager | luna上限のためterra mediumで代替起動・独立レビュー、Mock 9件成功。実起動未検証 |
