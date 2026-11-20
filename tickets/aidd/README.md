# AIDD 台帳

**状態の正本は各チケット この README は順序と入り口だけを保持**

- 形式：`tickets/aidd/TEMPLATE.md`（チケット形式 v2）
- 流れ：`docs/aidd/WORKFLOW.md`

## 次の一手

AIDD-008〜010 の light バッチは完了。P2 準備チケット AIDD-011〜016 を起票した。
次は AIDD-011（Hermes 参考ロジックの記録）と AIDD-012（ラベル付き評価コーパス）を完了し、両方を使って AIDD-013〜016 の P2 前提を解消する。その後 P2 の決定論的部分へ進み、実 LLM 接続前に OD-04 を WAITING_DIRECTOR で質問する。AIDD-017 は P3 着手前。

## キュー

- AIDD-011：DD-09 Hermes 参考ロジックの抽象仕様を記録（P2 準備）
- AIDD-012：正解ラベル付き評価コーパスを固定（P2 準備）
- AIDD-013：P2 マスキング・Triage の m11 と persisted-output の m17 を解消（011・012 後）
- AIDD-014：レビュー lease / retry と skill_patch の m12 を解消（011・012 後）
- AIDD-015：レビュー保存境界・provider 契約・設定の m14・m15 を解消（011 後、OD-04 の実提供元判断前は none/fake のみ）
- AIDD-016：m13 の P3/P4 運用・保護・restore 設計を確定（P3 着手前。P2 のブロッカーではない）

## BACKLOG

なし

## 完了

- AIDD-001〜003：設計資料の食い違いを修正
- AIDD-004：詳細設計 v1.1
- AIDD-005：P0 実機確認（`docs/research/p0-findings.md`）
- AIDD-006：P1 雛形（`./scripts/check.sh` 392 件成功）
- AIDD-007：P1 の堅牢化（409 件成功 v0.1.1）
- AIDD-008〜010：README・文書版表記・空 project の status（410 件成功）

## 未解決の引き継ぎ

- 4役の effort は medium（Claude Code・Codex とも 2026-11-19 オーナー決定）委任は範囲を狭く（AGENTS.md の恒久ルール）
- 推奨（未承認）：OD-01 はまず Mac / OD-09 herdr 統合は入れない / D-05 は MVP で全件人間承認
- P2 着手前に対応：詳細設計 §15 の m11〜m15・m17 と DD-09（Hermes 参考ロジックの記録）

## 変更履歴

| 日時 | 変更 | 理由 |
|---|---|---|
| 2026-11-19 | 初版作成 キュー AIDD-001〜004 | オーナーが修正プランの着手を指示 |
| 2026-11-19 | AIDD-001〜006 完了 AIDD-007 を BACKLOG に起票 | オーナーの目標「チケットを全て完了する」 MINOR は後回しの指示 |
| 2026-11-19 | AIDD-007 完了 キューと BACKLOG は空 | オーナーの目標「チケットを全て完了する」 |
| 2026-11-19 | 次の一手を推奨順で記載 Codex セッションへ引き継ぎ | オーナー指示 |
| 2026-11-19 | AIDD-008〜010 完了 | light バッチ実施、次は P2 準備 |
| 2026-11-20 | AIDD-011〜016 起票 | P2 準備の依存・承認境界を明記 |
