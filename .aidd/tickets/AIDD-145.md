# AIDD-145：知識とCLIの変更を分けて扱う

- Status：BACKLOG / Type：refactor / 重さ：normal
- 目的：大きくなったMemory CLIの変更を、公開操作を変えずに扱いやすくする。
- 受け入れ条件：
  1. parser定義とknowledge系を分離しても公開コマンド・引数・終了コードを維持する。
  2. 対象テストと安全な `./check.sh` が成功する。
- 根拠：`src/cos_memory/cli.py` が約2070行となった外部レビュー指摘F。後続で実施。
- 制約：実HOME・DB・ログ・モデル・ネットワーク禁止。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-30 | 起票 → BACKLOG | Manager | 外部レビュー指摘F |
