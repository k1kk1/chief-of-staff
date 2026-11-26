# AIDD-001：受け入れテストのフェーズ割当を統一

- Status：DONE
- Type：docs
- 重さ：normal
- Manager：Claude Code（Opus 5.5）
- Implementer / Reviewer（別の担当）：aidd_dev_junior / aidd_reviewer
- 関連する仕様 / 依存するチケット：`docs/ai-companion-requirements-v1.3.md` §10 / `docs/ai-companion-basic-design-v1.0.md` §10.2 / `docs/ai-companion-detailed-design-v1.0.md` §13.2 依存なし
- 目的 / 現状と期待する動作：要件 §10 の P2 に AT-15〜18 がなく 基本設計 §10.2 の P1 に AT-13 がない（reviewer の起動確認で MAJOR 1件）→ 3文書の割当を一致させる
- 非対象：受け入れテストの内容（合格条件）の変更
- 変更可のファイル / 変更禁止のファイル：変更可：`docs/ai-companion-requirements-v1.3.md`（§10 の表のみ） `docs/ai-companion-basic-design-v1.0.md`（§10.2 の表のみ）/ 変更禁止：その他の節 `docs/ai-companion-detailed-design-v1.0.md`（差異があれば報告のみ）
- 受け入れ条件：
  - 要件 §10 の P2 に AT-15〜18 を追記
  - 基本設計 §10.2 の P1 に AT-13（収集部分）を追記
  - 3文書の AT とフェーズの割当が一致
- 分割しない理由（受け入れ条件が3つを超える場合だけ）：なし
- 検証コマンド / 想定する結果 / 証拠の保存先：`grep -n 'AT-1[3-8]'` で3文書の該当行を比較 / 一致 / 返却に行番号を記載
- ユーザー承認が必要な判断 / 既存の承認：なし / 2026-11-19 修正プランの着手を承認

## 段階

- [x] 執筆
- [x] 内容レビュー
- [x] 同期確認

## 作業・検証の結果

- 要件 §10（requirements:365-368）と基本設計 §10.2（basic:491-494）の割当を一致させた（P2 に AT-15〜18・AT-12 の全体 P1 に AT-13 の収集部分 P4 に AT-14 の配布側）
- レビュー 001-1 の推奨により AT-12 の全体を P2 AT-14 の配布側を P4 へ上位側に追記（合格条件は不変）→ 詳細設計 §13.2 の割当とも一致
- 001-2 により要件 P2 の範囲列に Mask / Template / Triage を追記
- 確認：`grep -n 'AT-1[2-8]'` と集合比較（aidd_dev_junior の `verify_at.py`）

## 延期した確認

なし

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| 001-1 | MINOR | 詳細設計 §13.2 の AT-12・14 が上位の完了条件に無い | 上位表へ4セル追記（Manager） | Manager が grep で確認 | 1 |
| 001-2 | MINOR | 要件 P2 の範囲列にマスク等なし | 範囲列へ追記（Manager） | 同上 | 1 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-19 | 起票 → READY | Manager | オーナーが修正プランの着手を指示 |
| 2026-11-19 | READY → IN_PROGRESS | aidd_dev_junior（代替起動） | docs バッチ1を委任 |
| 2026-11-19 | IN_PROGRESS → IN_REVIEW | Manager | 執筆の返却を受領 |
| 2026-11-19 | IN_REVIEW → DONE | Manager | aidd_reviewer：BLOCKER・MAJOR 0件 MINOR 対応済み |

## 完了判定

受け入れ条件 / 確認の証拠 / 重大指摘0件 / 独立レビュー / 延期した確認の記録 / 文書の同期 / 残るリスク：満たす / 上記の確認 / 0件 / aidd_reviewer / なし / 要件・基本設計・設計根拠で同期済み / 各文書冒頭の版と更新日は未更新
