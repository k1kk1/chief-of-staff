# AIDD-139：未解決の参照が重なっても会話を同期する

- Status：DONE / Type：bugfix / 重さ：normal
- 目的：同じ未解決参照を繰り返し登録しても同期と解決を完了する。
- 受け入れ条件：
  1. 合成DBで未解決参照を重複登録・再同期・解決してもUNIQUE違反にならない。
  2. 既存の委任・返却リンクとambiguous判定を維持する。
- 根拠：`chat/store.py`・`chat/links.py` でNULL target重複後のresolveにUNIQUE違反が再現したとのレビュー指摘。
- 制約：実HOME・DB・ログ・設定・ネットワーク禁止。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-30 | 起票 → BACKLOG | Manager | オーナーからレビュー指摘の起票を依頼 |
| 2026-11-30 | BACKLOG → IN_PROGRESS | Manager | 試験運用に向けて着手 |
| 2026-11-30 | IN_PROGRESS → DONE | Manager | terra medium代替起動・独立レビュー2周、最終差分をManagerが確認。対象59件成功 |
