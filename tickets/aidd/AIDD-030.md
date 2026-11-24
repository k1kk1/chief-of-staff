# AIDD-030：知識の自動反映と直接 SQL による不採用

- Status：取り下げ
- Type：feature
- 重さ：normal
- Manager：親セッション
- Implementer / Reviewer：aidd_dev_mid / aidd_reviewer
- 関連する仕様 / 依存するチケット：AIDD-023 の再計画、要件 §4.4・詳細設計 §§9〜10、AIDD-020
- 目的：global を含む知識の安全な自動反映と、データを消さない事後不採用を実装する。
- 非対象：実 Provider 接続・外部送信、AI 判定の起動（AIDD-031）、配布経路（AIDD-024）、物理消去。
- 変更可：`src/ai_companion/store/`、`src/ai_companion/curator.py`、`src/ai_companion/orchestrator.py`、関連 `tests/`、直接 SQL 手順の関連文書、本チケット。その他は事前相談。
- 受け入れ条件：
  - global を含む候補を公開前に仕様どおり検証し、安全に検証できたものを事前人間承認なしで自動反映する。検証不能は隔離し、project 分離・秘匿保護を維持する。
  - 人が直接 SQL で不採用にでき、不採用データ・根拠・履歴は保持され、再処理で復活しない。必要な整合性と監査・projection 更新を保つ手順を示す。
  - 既存設計の approval ID 基準の projection revision、原子的更新、既存 DB migration を維持し、対象テストで確認する。
- 確認：対象 `unittest`、独立レビュー、バッチ末尾に `./scripts/check.sh`。証拠は本チケット。
- 承認：自動反映と不採用データの保持・直接テーブル編集はオーナー決定済み。外部送信・物理消去は承認なし。

## 段階

- [x] 計画
- [ ] 実装
- [ ] テスト
- [ ] レビュー
- [ ] バージョン更新
- [ ] 統合確認
- [ ] 届ける
- [ ] 動作確認

## 作業・検証の結果

検証器の注入境界、検証不能時の隔離、不採用記録・再公開阻止、approval ID 基準 revision、schema v5、直接 SQL 手順を実装。部分差分の独立再レビューは BLOCKER・MAJOR 0件。`./scripts/check.sh` は schema 版のテスト修正前に491件中1件失敗、修正後491件成功（テスト修正は未レビュー）。実運用の global 適格性判定器は未実装で、global 自動公開は未達。解除条件：実判定器の選定・実装と安全性確認。

## 延期した確認

実 Provider・外部送信は AIDD-027、配布経路は AIDD-024、AI 判定は AIDD-031。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R-01 | MAJOR | rollback が不採用済み知識を再公開 | exclusion・tombstone の存在時に拒否し回帰テスト追加 | 解消、BLOCKER・MAJOR 0件 | 2 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-21 | 起票 → READY → IN_PROGRESS | Manager | AIDD-023 再計画と文書同期後に委任 |
| 2026-11-21 | IN_PROGRESS → IN_REVIEW | Manager | 部分実装と対象テストを返却、global 実判定器は未実装 |
| 2026-11-21 | IN_REVIEW → IN_PROGRESS | Manager | rollback が不採用済み知識を復活させる MAJOR 1件を修正 |
| 2026-11-21 | IN_PROGRESS → IN_REVIEW | Manager | rollback を修正、対象テスト10件成功 |
| 2026-11-21 | IN_REVIEW → IN_PROGRESS | Manager | tombstone 後 rollback の回帰テスト不足を修正 |
| 2026-11-21 | IN_PROGRESS → IN_REVIEW | Manager | 回帰テストを追加し対象テスト11件成功 |
| 2026-11-21 | IN_REVIEW → BLOCKED | Manager | 部分差分の重大指摘は解消、実運用の global 適格性判定器が未実装 |
| 2026-11-22 | BLOCKED → IN_PROGRESS | Manager | AIDD-023 の再計画実装後、統合確認の保護ファイル問題を残しつつ実行可能な範囲を進める |
| 2026-11-22 | IN_PROGRESS → IN_REVIEW | Manager | 直接 SQL 手順と一時 DB 試験を追加。実判定器は安全な positive 根拠が未確定 |
| 2026-11-22 | IN_REVIEW → WAITING_DIRECTOR | Manager | 独立レビュー MAJOR 1件：global 実判定器未実装。信頼できる positive 根拠の供給元を判断できず Hermes に具体案を提示 |
| 2026-11-22 | WAITING_DIRECTOR → BLOCKED | Manager | Hermes が安全な事実源の確認まで隔離を維持し、構造化 fact と来歴を AIDD-034 へ分割すると回答 |
| 2026-11-24 | BLOCKED → 取り下げ | Manager | 安全境界をスコープ外とするオーナー決定 global は v0 で扱わない |

## 質問

- 質問：global 公開の positive 判定に使う、信頼できる非機密・project 非依存の事実源をどう確保するか。
- 背景：既存候補は自由文と自己申告の scope が中心で、候補の安全性を構造的に保証できない。全件公開は秘匿・project 分離に反し、全件隔離のままでは自動反映の受入条件を実証できない。
- 選択肢案：① 信頼境界内の固定・非機密データ源から生成する専用構造化 fact 型と来歴を新設し、その型だけを自動公開する（推奨。具体的なデータ源と生成境界を指定） ② 安全な事実源が確保されるまで全件隔離を維持し、判定器を後続に分割する。
- 回答（2026-11-22 Hermes）：②を選択。信頼できる事実源の確認まで global を隔離し、事実源・分類保証を架空に作らない。専用構造化 fact 型と来歴の検証は AIDD-034 に分割。AIDD-030 は未達を明記して BLOCKED を維持する。

## 今回の部分実装（2026-11-22）

- 直接 SQL 不採用の手順と一時 DB 回帰試験を追加。対象34試験成功。独立レビューは当該部分に重大指摘なし、チケット全体では実判定器未実装の MAJOR 1件。文書SQLと試験SQLの将来の乖離は MINOR。
- 現行の自由文候補には機密分類・project 非依存性・複数 project 根拠を構造的に保証する来歴がなく、scope 等の自己申告だけでは安全な positive 集合を作れないため隔離を維持。
- 代案：信頼境界内で生成した専用の構造化 fact 型と保証されたデータ源・来歴を持つ候補のみ positive とする。新たなスキーマ・根拠設計が必要で、未実装。実判定器と global の安全な公開は未検証。

## 完了判定

受入条件・対象テスト・独立レビュー重大指摘0件・統合確認・未検証の記録。
