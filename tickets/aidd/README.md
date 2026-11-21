# AIDD 台帳

**状態の正本は各チケット この README は順序と入り口だけを保持**

- 形式：`tickets/aidd/TEMPLATE.md`（チケット形式 v2）
- 流れ：`docs/aidd/WORKFLOW.md`

## 次の一手

AIDD-008〜010 の light バッチは完了。次は P2 準備：DD-09、詳細設計 §15 の m11〜m15・m17、ラベル付き評価コーパスを起票する。
その後 P2 の決定論的部分に進み、実 LLM 接続前に OD-04 を WAITING_DIRECTOR で質問する。

## キュー

なし

## BACKLOG

なし

## 完了

- AIDD-001〜003：設計資料の食い違いを修正
- AIDD-004：詳細設計 v1.1
- AIDD-005：P0 実機確認（`docs/research/p0-findings.md`）
- AIDD-006：P1 雛形（`./scripts/check.sh` 392 件成功）
- AIDD-007：P1 の堅牢化（409 件成功 v0.1.1）
- AIDD-008〜010：README・文書版表記・空 project の status（410 件成功）
- AIDD-011：Pi で AIDD を自走させる環境（`scripts/pi-manager.sh`・`.pi/skills/aidd-dev-pi`）

## 未解決の引き継ぎ

- Pi の拡張（書き込み禁止の場所・不可逆な操作の拒否・handoff・notify）は 2026-11-21 オーナー判断で見送り 必要になった時に再提案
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
| 2026-11-21 | AIDD-011 を起票し着手 | オーナーが Pi での自走環境づくりを指示 |
| 2026-11-21 | AIDD-011 を WAITING_DIRECTOR へ | オーナーが Pi のログインを後回しに指示 |
| 2026-11-21 | AIDD-011 完了 | ログイン後の実行確認がすべて成功 |
