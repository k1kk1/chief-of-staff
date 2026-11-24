# AIDD-046：`knowledge add` で知識を手動追加し 自動追加と見分ける

- Status：DONE
- Type：feature
- 重さ：normal
- Manager：Claude Code の親セッション
- Implementer / Reviewer（別の担当）：aidd_dev_mid / aidd_reviewer
- 関連する仕様 / 依存するチケット：AIDD-042・043 schema 7
- 目的：手動で知識を登録し 手動と自動の区別をデータとして持つ
- 現状：登録コマンドがない 由来は `approvals.actor` からの推測だけ
- 非対象：安全境界・モデル品質・知識の質の評価・global・Skill の手動追加・編集
- 変更可のファイル / 変更禁止のファイル：変更可 `src/ai_companion/store/`・`src/ai_companion/cli.py`・`src/ai_companion/session_start.py`・`src/ai_companion/distribute.py`・`README.md`・関連テスト / 変更禁止 その他
- 受け入れ条件：
  - `knowledge add "<文>" [--project ID] [--by 作成者] [--note 根拠]` で公開され 次の `start codex` に含まれ `knowledge revoke` で取り消せる（300文字まで 秘匿化の対象は拒否）
  - 由来を新しい表 `knowledge_origins`（知識 ID・版・`manual` / `auto`・作成者・根拠・日時）に保存し 手動・自動・巻戻しのすべての版に記録する schema 7 への移行で既存の知識は `auto`
  - `knowledge list` と `start codex` に手動 / 自動を表示し `knowledge list --origin manual|auto` で絞れる
- 検証：対象の単体テスト（受け入れ条件ごとに1〜3件）と移行のテスト Mock の自動 E2E は既存の1本に追加
- 承認：2026-11-24 オーナー「2 はい 手動追加 自動追加が判別できるようなデータ構造」

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [x] バージョン更新（0.4.0）
- [x] 統合確認（047 とまとめて実施 602件成功）
- [x] 届ける
- [x] 動作確認（Mock の自動 E2E 実 DB の一時コピーで `knowledge list`・`status`）

## 作業・検証の結果

- 実装：`knowledge add`・`knowledge_origins`（schema 7）・`--origin`・読み取り前の移行
- テスト：対象106件成功（担当と Manager） 全件は047とまとめて実施
- レビュー：1周目 MAJOR 1件 → 修正 → 2周目 BLOCKER 0件・MAJOR 0件
- 既知の問題：手動と自動で同じ文が重複し得る 書込み中は古い版の読み取りが終了コード3

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R1 | MAJOR | 表なしの schema 6 の DB で `knowledge list` が OperationalError 実 DB のコピーで再現 | 読み取り専用で開く前に移行 | 解消 | 1 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-24 | 起票 → READY → IN_PROGRESS | Manager | オーナー承認 aidd_dev_mid へ委任 |
| 2026-11-24 | IN_PROGRESS → IN_REVIEW | Manager | 実装返却 対象104件成功 |
| 2026-11-24 | IN_REVIEW → IN_PROGRESS | Manager | MAJOR 1件 修正1周目 |
| 2026-11-24 | IN_PROGRESS → IN_REVIEW → DONE | Manager | 再レビュー BLOCKER・MAJOR 0件 |

## 完了判定

受け入れ条件3つを対象テスト・自動 E2E・レビューで確認 全件確認は047とまとめて実施
