# AIDD-126：会話の道具呼出と結果を記憶から参照する

- Status：DONE / Type：bugfix / 重さ：normal
- 目的：Pi・Claude Code・Codexの会話に含まれる道具呼出と結果、明示的なworker返却を取り込む。
- 受け入れ条件：
  1. 3形式の合成会話で道具呼出と対応結果を1ターンごとに `tool` として保存し、各4KBの上限を守る。
  2. 明示的な委任・返却の記録を `delegate`・`return` として保持し、既存会話を再同期しても重複させない。
  3. 既存本文・候補・知識由来を保護し、合成テストと独立レビュー・統合確認を通す。
- 制約：実HOME・DB・ログ・設定・hook・launchd・モデル・ネットワークは禁止。形式ごとの未確認要素は推測で確定しない。
- 根拠：`docs/orchestrator/memory-v2.md` §6.2。2026-11-29 オーナー指示をCOS担当経由で受領。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-29 | 起票 → IN_PROGRESS | Manager | 3形式すべてでtool/return取込が未実装と合成調査で確認 |
| 2026-11-30 | IN_PROGRESS | Manager | 3形式を統合、独立レビュー重大指摘なし・全1289件成功 |
| 2026-11-30 | IN_PROGRESS → DONE | Manager | 複製DB再同期でtoolはPi 2001・Claude 729・Codex 144件。複製DBでlearn最大5件を確認。実DBへの再同期は未実施 |
