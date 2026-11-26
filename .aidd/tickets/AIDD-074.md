# AIDD-074：オーケストレーターの Claude Code 会話を会話木に取り込む

- Status：IN_REVIEW
- Type：feature
- 重さ：normal
- Manager：Pi
- Implementer / Reviewer：aidd_dev_mid / aidd_reviewer（別セッション）
- 関連する仕様：`docs/memory/conversation-tree-basic-design.md` CT-BD-02・07、`docs/memory/conversation-tree-detailed-design.md`、既存 Hermes 取込と Claude Code adapters
- 目的：Hermes と Claude Code の管理役会話を1本の連番へ取り込み、作業セッションは含めない
- 選択：Claude Code の対象 JSONL ファイルを設定で明示指定する。Orca タブ名の変化や作業ログ混在に依存せず、既存の入力元設定と整合する。必要な将来の切替は設定追加で行う
- 非対象：`.cos/`・`tickets/cos/`、既存 ct_nodes の更新・削除、従量課金
- 変更可：`src/cos_memory/`、関連する `tests/memory/`、`docs/memory/`・README の必要な箇所。台帳・チケットは Manager のみ
- 受け入れ条件：
  1. Mock Claude Code ログで指定管理役だけが ct_items に入り作業セッションは入らず、`./check.sh` 成功
  2. 本番 `ct sync` を1回実行し ct_items > 351、最新 occurred_at が 2026-11-27（件数・時刻を記録）
  3. コミット・push 済み、git status クリーン
- 承認：2026-11-27 オーナーが実装・本番同期・push を指示。対象ログ `~/.claude/projects/-Users-kikki-src-chief-of-staff/5be699b8-2a4c-4813-8893-0123be1c7aed.jsonl`

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [ ] レビュー
- [x] バージョン更新
- [ ] 統合確認
- [ ] 届ける
- [ ] 動作確認

## 作業・検証の結果

対象テストと独立再レビュー重大指摘0件、全742件成功。事前バックアップ `~/.cos-memory/backups/companion-20261126T232638Z.sqlite3`。本番 sync を1回実行し109件追加・合計460件、最新 2026-11-26T23:25:44.195Z（日本時間 2026-11-27）。build の AttributeError で終了コード1、view/index は未更新。原因修正中。

## 延期した確認

なし

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R1 | MAJOR | 複数テキストを持つ1レコードで一意キーが衝突し取込が失敗 | 同一roleを統合 | 重大指摘0件 | 1 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-27 | READY → IN_PROGRESS | Manager | オーナー依頼 A に着手 |
| 2026-11-27 | IN_PROGRESS → IN_REVIEW | Manager | 実装と対象65件成功 |
| 2026-11-27 | IN_REVIEW → IN_PROGRESS | Manager | R1 修正を依頼 |
| 2026-11-27 | IN_PROGRESS → IN_REVIEW | Manager | R1 修正と対象25件成功 |
| 2026-11-27 | IN_REVIEW → IN_PROGRESS | Manager | 全件確認11件失敗を修正 |
| 2026-11-27 | IN_PROGRESS → IN_REVIEW | Manager | schema 10 期待値修正、全742件成功 |
| 2026-11-27 | IN_REVIEW → IN_PROGRESS | Manager | 本番 sync の build が AttributeError |
| 2026-11-27 | IN_PROGRESS → IN_REVIEW | Manager | build 設定の伝播修正と対象10件成功 |

## 完了判定

未完了
