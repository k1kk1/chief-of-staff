# AIDD-141：移行後も定期実行を新しい入口で使う

- Status：BACKLOG / Type：bugfix / 重さ：normal
- 目的：旧homeからの移行後も承認済みの `cos schedule run` 入口で定期実行する。
- 受け入れ条件：
  1. 一時HOME・偽launchctlの移行で旧設定を保護し、新homeの `cos schedule run` を登録する。
  2. 再実行しても登録が重複せず、任意の時刻とlimitが維持される。
- 根拠：移行の再登録でpython module＋PYTHONPATHの旧形式に戻るとのレビュー指摘。
- 制約：実launchd・HOME・DB・設定を変更しない。実登録の変更は承認後。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-30 | 起票 → BACKLOG | Manager | オーナーからレビュー指摘の起票を依頼 |
