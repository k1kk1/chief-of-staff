# AIDD-131：非会話イベントを学習失敗に数えない

- Status：取り下げ / Type：bugfix / 重さ：light
- 目的：非会話イベントと、会話messageが不足している実際の不整合を区別して集計する。
- 受け入れ条件：
  1. 合成fixtureの会話に対応しないeventは学習対象外として扱い、失敗に加算しない。
  2. 対応するはずのmessageが欠落した場合は対象外と誤認せず、再同期できる状態を保つ。
- 根拠：複製learnで `triage_segment_has_no_chat_messages` が6件報告された。
- 制約：実HOME・DB・ログ・設定・launchd・モデル・ネットワーク禁止。根拠なくエラーを握りつぶさない。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-30 | 起票 → IN_PROGRESS | Manager | eventとmessage不一致の分類依頼 |
| 2026-11-30 | IN_PROGRESS → 取り下げ | Manager | 複製DBの6件は全て会話eventを含み、非会話として除外できない。提案差分は統合せず不足を維持 |
