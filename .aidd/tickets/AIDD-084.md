# AIDD-084：cos コマンドで起動・委任する操作を設計する

- Status：DONE
- Type：docs / 重さ：normal
- Manager：Pi / Implementer：aidd_dev_mid / Reviewer：aidd_reviewer
- 目的：`cos` コマンドの統合・起動・再作成・4種類のホストを、要件定義→基本設計→詳細設計の順に設計し、実装可能な単位へ分割する
- 入力：`.aidd/research/cos-command-brief.md`（オーナー承認済み。確定事項と未検証を区別）
- スキル：`~/.claude/skills/aidd-req/SKILL.md` と `~/.claude/skills/aidd-hld/SKILL.md` および指定のテンプレート・参照資料
- 制約：旧コマンド・既存フック・launchd互換を維持。既存フックやlaunchdは再登録しない。オーナーが COS オーケストレーター部分もこの依頼では AIDD で扱うと指示。品質・安全境界の評価はプロジェクトの検証範囲に従う
- 所有範囲：新設する `docs/orchestrator/cos-command-*.md` のみ。既存 `src/`・設定・`.cos/`・台帳・チケットは変更しない。起票とチケット分割は Manager が行う
- 受け入れ条件：
  1. 13節テンプレートの要件定義・基本設計と、実装に必要な詳細設計が作成される
  2. 未検証事項と確認手段、外部操作・課金の承認境界、旧コマンド互換、ホスト別の失敗・返却を記録する
  3. 独立レビューと関連文書の同期確認を行い、実装チケットの依存順と所有範囲を Manager に返す
- 承認：2026-11-28 オーナー承認済みの briefing と設計・実装依頼

## 段階

- [x] 執筆
- [x] 内容レビュー
- [x] 同期確認

## 作業・検証の結果

要件・基本・詳細の3文書を作成。既存両CLIの --help 成功。独立レビュー待ち。外部ホスト・実モデルの動作は未検証。

## 延期した確認

なし

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R1 | MAJOR | 承認済み `cos knowledge reject` が詳細設計で未決扱い | トップレベル旧verbへの振分・互換を修正 | 重大指摘0件 | 2 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | READY → IN_PROGRESS | Manager | オーナー承認のコマンド統合依頼 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 3文書を受領し独立レビューへ |
| 2026-11-28 | IN_REVIEW → IN_PROGRESS | Manager | R1 仕様不一致を修正 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | R1修正と文書同期 |
| 2026-11-28 | IN_REVIEW → IN_PROGRESS | Manager | 旧verbの実際の位置の不一致を修正 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 実CLI helpと3文書を同期 |
| 2026-11-28 | IN_REVIEW → DONE | Manager | 独立最終レビュー重大指摘0件、実装チケットを分割 |

## 完了判定

3文書・関連同期・独立レビューと実装チケット分割を確認。外部CLI接続や実装後Mockは未検証。
