# AIDD-002：用語と ID の対応を統一

- Status：DONE
- Type：docs
- 重さ：normal
- Manager：Claude Code（Opus 5.5）
- Implementer / Reviewer（別の担当）：aidd_dev_junior / aidd_reviewer
- 関連する仕様 / 依存するチケット：`docs/ai-companion-requirements-v1.3.md` §4.2・§11 / `docs/ai-companion-basic-design-v1.0.md` §3.2・§11.3 依存：AIDD-001（同じファイルのため順に実施）
- 目的 / 現状と期待する動作：要件 §4.2 の概念データ名（`skill_candidates` など）が基本設計 §3.2（`knowledge_proposals` など）と異なる 要件 D-01〜08 と基本設計 OD-01〜08 の番号と中身がずれ D-03・D-05 の行き先が不明
- 非対象：データモデルの設計変更 未決事項の決定
- 変更可のファイル / 変更禁止のファイル：変更可：`docs/ai-companion-requirements-v1.3.md`（§4.2 の概念データの段落のみ） `docs/ai-companion-basic-design-v1.0.md`（§11.3 のみ）/ 変更禁止：その他
- 受け入れ条件：
  - 要件 §4.2 の概念データ名を基本設計 §3.2 に合わせ 追加の4単位（projects・log_templates・projections・audit_metrics）を明記
  - 基本設計 §11.3 に D-01〜08 と OD-01〜08 の対応表を追加し D-03・D-05 の扱いを明記
- 分割しない理由（受け入れ条件が3つを超える場合だけ）：なし
- 検証コマンド / 想定する結果 / 証拠の保存先：両文書の該当節を目視で照合 / 名称と対応が一致 / 返却に行番号を記載
- ユーザー承認が必要な判断 / 既存の承認：なし / 2026-11-19 修正プランの着手を承認

## 段階

- [x] 執筆
- [x] 内容レビュー
- [x] 同期確認

## 作業・検証の結果

- 要件 §4.2（requirements:137）の概念データ名を基本設計 §3.2 の16名に合わせ 改称と追加を明記
- 基本設計 §11.3 の後（basic:549-562）に D-01〜08 ↔ OD-01〜08 の対応表を追加（D-03・D-05 の扱いを明記）
- 確認：`verify_names.py` で16/16 一致

## 延期した確認

なし

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| 002-1 | MINOR | 改称と skills 追加に触れていない | 注記に1句追記（Manager） | Manager が目視で確認 | 1 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-19 | 起票 → READY | Manager | オーナーが修正プランの着手を指示 |
| 2026-11-19 | READY → IN_PROGRESS | aidd_dev_junior（代替起動） | docs バッチ1を委任 |
| 2026-11-19 | IN_PROGRESS → IN_REVIEW | Manager | 執筆の返却を受領 |
| 2026-11-19 | IN_REVIEW → DONE | Manager | aidd_reviewer：BLOCKER・MAJOR 0件 MINOR 対応済み |

## 完了判定

受け入れ条件 / 確認の証拠 / 重大指摘0件 / 独立レビュー / 延期した確認の記録 / 文書の同期 / 残るリスク：満たす / 上記の確認 / 0件 / aidd_reviewer / なし / 要件・基本設計・設計根拠で同期済み / 各文書冒頭の版と更新日は未更新
