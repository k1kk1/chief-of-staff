# AIDD 台帳

**状態の正本は各チケット この README は順序と入り口だけを保持**

- 形式：`tickets/aidd/TEMPLATE.md`（チケット形式 v2）
- 流れ：`docs/aidd/WORKFLOW.md`

## 次の一手

AIDD-013 と AIDD-018 は IN_REVIEW を維持する。残り条件は AIDD-013 の Q1（mask view の永続化確認の扱い）の回答だけ。「はい」なら両チケットを DONE に変更する（スキーマ・データの変更なし）。今回の評価で Claude `single_correction` は閉鎖の想定で再現 1/3、C 全体は候補 digest 8/10・false skip 0/3・false candidate 0/1。segment 横断の非対応付けと `log_templates` の保存・再読込はテストで確認済み。`./scripts/check.sh` 478件成功、独立レビュー BLOCKER/MAJOR 0件（MINOR 2件は AIDD-018 に記録して後回し）。Q1 の回答後は AIDD-016（P3 着手前）。実データ・token volume は未測定。OD-04 は実接続前に AIDD-027 で判断。知識は承認なしで自動取り込み・事後に訂正・削除（2026-11-21 オーナー決定）。評価ブランチ由来の AIDD-020〜029 は BACKLOG。

## キュー

- AIDD-013：Q1 の回答後に完了判定（IN_REVIEW）
- AIDD-018：AIDD-013 の Q1 の回答後に完了判定（IN_REVIEW）
- AIDD-016：自動取り込み前提の protect・restore 設計を確定（m13 P3 着手前。P2 のブロッカーではない）

## 承認待ち

- AIDD-013 の Q1：mask view の永続化確認の扱い（AIDD-018 も同じ回答で判定）
- AIDD-027：LLM提供元・送信可能データ範囲・費用上限（OD-04 詳細はチケットの「質問」）

## BACKLOG

- AIDD-015：OD-04 の実 provider・費用上限は未決。判断は AIDD-027 に集約
- AIDD-020：自動知識方針・m11〜m15/m17 の残りの仕様同期（DD-09 は AIDD-011 で完了）
- AIDD-021：P1テスト不安定性の切り分け
- AIDD-028：AIDD-012 のコーパスに知識の適用/非適用の正解ラベルと隠し正解鍵を追加
- AIDD-023：知識の自動公開・利用と事後訂正ライフサイクル
- AIDD-024：自動知識の配布物生成と新規セッション読込（AIDD-023後）
- AIDD-025：隔離ブラックボックス評価ハーネス（AIDD-020〜024後）
- AIDD-029：承認済みLLM Provider接続と外部通信ガード（AIDD-027回答後）
- AIDD-026：第三者ペルソナAIによる品質・性能評価と改善ループ（AIDD-025・027・029後）

## 完了

- AIDD-001〜003：設計資料の食い違いを修正
- AIDD-004：詳細設計 v1.1
- AIDD-005：P0 実機確認（`docs/research/p0-findings.md`）
- AIDD-006：P1 雛形（`./scripts/check.sh` 392 件成功）
- AIDD-007：P1 の堅牢化（409 件成功 v0.1.1）
- AIDD-008〜010：README・文書版表記・空 project の status（410 件成功）
- AIDD-011：DD-09 Hermes 参考ロジックの抽象仕様を記録（独立レビュー合格、統合確認410件）
- AIDD-012：合成ラベル付き評価コーパスを固定（対象テスト51件、独立レビュー合格、統合確認410件。実データ評価は未実施）
- AIDD-019：Pi で AIDD を自走させる環境（`scripts/pi-manager.sh`・`.pi/skills/aidd-dev-pi`）
- AIDD-022：取り下げ（AIDD-013・017・018 と重複）

## 未解決の引き継ぎ

- Pi の拡張（書き込み禁止の場所・不可逆な操作の拒否・handoff・notify）は 2026-11-21 オーナー判断で見送り 必要になった時に再提案
- 4役の effort は medium（Claude Code・Codex とも 2026-11-19 オーナー決定）委任は範囲を狭く（AGENTS.md の恒久ルール）
- 推奨（未承認）：OD-01 はまず Mac / OD-09 herdr 統合は入れない
- 知識の取り込み（2026-11-21 オーナー決定）：承認なしで自動取り込み・利用し事後に訂正・無効化・削除 D-05「MVP で全件人間承認」は取り下げ 上位文書への反映は AIDD-020
- 別セッション（AI-Companion・評価・Pi 導入）は 2026-11-21 に終了 作業は統合後の main の1セッションで進める worktree とブランチは残置
- 詳細設計 §15 の残り（m11〜m12・m14〜m15・m17）は AIDD-020。ブラックボックス評価設計 v0.1 は提案であり、AIDD-020で承認済み方針との不整合を同期する。
- 知識・スキルの分類案は `docs/ai-companion-knowledge-organization.md` を参照し、AIDD-020・023・024で検討する。
- P1テストの不安定性は詳細な再現情報が未記載。AIDD-021で対象・条件・再現性を確認し、再現できない場合も試行条件を記録する。
- 性能閾値・最低標本数・信頼水準は未決。AIDD-026は初回ベースラインを事前登録し、結果を見て合格条件を後付けしない。

## 変更履歴

| 日時 | 変更 | 理由 |
|---|---|---|
| 2026-11-19 | 初版作成 キュー AIDD-001〜004 | オーナーが修正プランの着手を指示 |
| 2026-11-19 | AIDD-001〜006 完了 AIDD-007 を BACKLOG に起票 | オーナーの目標「チケットを全て完了する」 MINOR は後回しの指示 |
| 2026-11-19 | AIDD-007 完了 キューと BACKLOG は空 | オーナーの目標「チケットを全て完了する」 |
| 2026-11-19 | 次の一手を推奨順で記載 Codex セッションへ引き継ぎ | オーナー指示 |
| 2026-11-19 | AIDD-008〜010 完了 | light バッチ実施、次は P2 準備 |
| 2026-11-20 | AIDD-011〜016 起票 | P2 準備の依存・承認境界を明記 |
| 2026-11-20 | AIDD-011/012 完了 | 独立レビュー BLOCKER・MAJOR なし、統合確認410件成功。次は AIDD-013〜015 |
| 2026-11-20 | AIDD-013〜015 のレビュー・統合確認を反映 | 独立レビュー全件 MAJOR/BLOCKER なし、`./scripts/check.sh` 453件成功。013 の追加評価は未検証のため DONE にせず、015 の OD-04 境界を記録 |
| 2026-11-20 | AIDD-014/015 完了、013 は IN_REVIEW 維持 | Manager 判断。014/015 は受入条件確認済み。013 の実データ等の追加評価は未検証 |
| 2026-11-21 | AIDD-017 を READY 起票 | P2 template module を独立実装し AIDD-013 のテンプレート統合評価へ接続 |
| 2026-11-21 | AIDD-017 完了、AIDD-013 は IN_REVIEW 維持 | AT-16・合成5例の A/B/template 評価と独立レビューを確認。`./scripts/check.sh` 462件成功。C digest の重要事実再現・token volume・実データ評価は未測定で、次は digest 実装・統合 |
| 2026-11-21 | AIDD-018 READY 起票 | safe events から digest・judge job を生成する実装範囲と C 評価を切り出し、AIDD-013 の未測定項目へ接続 |
| 2026-11-21 | AIDD-013/018 の再評価・再レビュー・統合確認を反映、両者 IN_REVIEW 維持 | 候補 digest 7/7、false skip 0/3、false candidate 0/1。独立再レビュー MAJOR/BLOCKER 0件、`./scripts/check.sh` 475件成功。Claude single_correction、segment横断、生成 mask/template view のDB保存・再読込は未測定。具体的な次の一手を記録 |
| 2026-11-21 | AIDD-019（Pi 環境 別セッションでは AIDD-011）を起票し着手 | オーナーが Pi での自走環境づくりを指示 |
| 2026-11-21 | AIDD-019 を WAITING_DIRECTOR へ | オーナーが Pi のログインを後回しに指示 |
| 2026-11-21 | AIDD-019 完了 | ログイン後の実行確認がすべて成功 |
| 2026-11-21 | 評価ブランチで AIDD-011〜019 を起票（統合後 AIDD-020〜028）し承認待ち・BACKLOGと依存順を記載 | 自動知識ライフサイクルとブラックボックス評価のロードマップ |
| 2026-11-21 | 評価ブランチで AIDD-020 を追加しAIDD-017（統合後 AIDD-029・026）のProvider依存を接続 | レビューMAJOR：実Provider接続チケットの欠落 |
| 2026-11-21 | 3セッション（AI-Companion・Pi 導入・評価）を統合 | 番号の衝突を解消：Pi の 011→019、評価の 011〜020→020〜029。重複・衝突は各チケットの「統合メモ」 |
| 2026-11-21 | 知識の自動取り込みを確定し D-05 を取り下げ AIDD-016 の範囲変更・022 取り下げ・028 縮小 | オーナー回答（1 はい／2 一任）|
| 2026-11-21 | AIDD-013/018 の残り条件を評価し IN_REVIEW 維持 Q1 を起票 | `single_correction`・segment 横断・`log_templates` 保存を確認 mask view の保存先が仕様にない `./scripts/check.sh` 478件成功 レビュー BLOCKER/MAJOR 0件 |
