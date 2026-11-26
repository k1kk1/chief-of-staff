# AIDD-005：P0 実機確認（herdr・ログ形式・Pi）

- Status：DONE
- Type：research
- 重さ：normal
- Manager：Claude Code（Opus 5.5）
- Implementer / Reviewer（別の担当）：aidd_dev_mid / aidd_reviewer
- 関連する仕様 / 依存するチケット：`docs/ai-companion-detailed-design-v1.0.md` §3・§15 / `docs/ai-companion-basic-design-v1.0.md` §10.1
- 目的 / 現状と期待する動作：詳細設計 §15 の OD-02・OD-03・DD-03・DD-04 を実機で確認し 匿名化サンプルの方針を決める
- 非対象：実装 実ログの本文の複製
- 変更可のファイル / 変更禁止のファイル：変更可：`.aidd/research/p0-findings.md`（新規）/ 変更禁止：`docs/` の上位3文書
- 受け入れ条件：
  - OD-02・OD-03・DD-03・DD-04 の確認結果を記録
  - 匿名化サンプルの作り方を確定
- 分割しない理由（受け入れ条件が3つを超える場合だけ）：なし
- 検証コマンド / 想定する結果 / 証拠の保存先：確認したコマンドと結果を返却 / 未確認は「未確認」と明記
- ユーザー承認が必要な判断 / 既存の承認：Pi への接続はしない（オーナーの環境操作が必要）Pi の項目は「未確認」で記録

## 段階

- [x] 調査
- [x] 報告
- [x] 判断

## 作業・検証の結果

- 報告：`.aidd/research/p0-findings.md`（v0.2）OD-02・OD-03・DD-03・DD-04 を開発機で確認 匿名化は許可リスト方式で13ファイル再検証し違反0
- 判断（Manager）：結果を採用し詳細設計へ反映（AIDD-004）Pi は未確認のまま延期 Codex の追加標本は P1 で取得

## 延期した確認

- Pi の herdr・Python・SQLite・ログの置き場所（オーナーの環境操作が必要 p0 §9 にコマンド案）
- `pane_exited` 等の未観測イベントの実発火 herdr 統合導入後の `agent_session`
- Codex 0.170.0 の追加標本
- R2-02（許可リストの保全）・R2-04（検証器の誤検出）は AIDD-006 で対応

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R-01 | MAJOR | データ由来の辞書キーが匿名化で残存 | 許可リスト方式へ作り直し 13 ファイル再検証 | 解消 | 1 |
| R-02〜R-09 | MINOR | 表現の過大・件数の誤記・キーパス不足ほか | 指摘どおり修正 | 解消 | 1 |
| R2-01・R2-03 | MINOR | MCP 名の行・数値の更新漏れ | Manager が修正 | - | 1 |
| R2-02・R2-04 | MINOR | 許可リストの保全・検証器の誤検出 | AIDD-006 へ | - | 0 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-19 | 起票 → BACKLOG | Manager | オーナーが修正プランの着手を指示 |
| 2026-11-19 | BACKLOG → READY → IN_PROGRESS | aidd_dev_mid（代替起動） | オーナーの目標「チケットを全て完了する」 Pi は未確認で記録する方針 |
| 2026-11-19 | IN_PROGRESS → IN_REVIEW | Manager | 調査・報告の返却を受領（.aidd/research/p0-findings.md） |
| 2026-11-19 | IN_REVIEW → IN_PROGRESS | aidd_dev_mid | 修正1周目（MAJOR 1 件） |
| 2026-11-19 | IN_PROGRESS → IN_REVIEW → DONE | Manager | 再レビュー BLOCKER・MAJOR 0 件 |

## 完了判定

受け入れ条件 / 確認の証拠 / 重大指摘0件 / 独立レビュー / 延期した確認の記録 / 文書の同期 / 残るリスク：満たす / p0-findings §10 と再レビュー / 0件 / aidd_reviewer / 上記 / 詳細設計は AIDD-004 で同期 / 標本が同一オーナーの2日分に偏る
