# AIDD-146：変更時にCIで全件確認する

- Status：BACKLOG / Type：feature / 重さ：normal
- 目的：push・PRで既存の統合確認を再現する。
- 受け入れ条件：
  1. GitHub Actionsのubuntu runnerでpush・PR時に `./check.sh` が成功する。
  2. macOS限定・Node条件のskipと `.cos` の相対symlinkをcheckout時に正しく扱う。
  3. 初回Actions実行成功を確認して完了する。
- 承認：ubuntu runner・pushとPRをオーナーが承認（2026-11-30）。
- 制約：実行のための外部push・公開は防護柵5に従い、実行前に承認範囲を確認する。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-30 | 起票 → BACKLOG | Manager | 外部レビュー指摘G・ubuntu runnerをオーナー承認 |
