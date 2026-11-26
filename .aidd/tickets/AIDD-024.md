# AIDD-024：自動知識の配布物生成と新規セッション読込

- Status：取り下げ
- 第一目標の優先順：AIDD-023 の正本・訂正契約が利用可能になった後、一時環境で新規セッション読込まで確認する。詳細は `.aidd/docs/aidd-032-roadmap.md`。
- 統合メモ（2026-11-21）：別セッションの評価ブランチでは AIDD-015。重複なし
- Type：feature
- 重さ：normal
- Manager：親セッション
- Implementer / Reviewer（別の担当）：aidd_dev_mid / aidd_reviewer
- 関連する仕様 / 依存するチケット：AIDD-023、詳細設計 §§9, 10.5・AT-11, 14
- 目的 / 現状と期待する動作：知識の単一正本からCodex/Claude Code向け配布物を再生成し、新規セッションが有効なproject範囲の知識を読み込める。
- 非対象：実環境への自動上書き・herdr統合・OD-06未決事項の決定。
- 変更可のファイル / 変更禁止のファイル：変更可：`src/cos_memory/distribute.py`相当の配布処理、対応する`tests/`、本チケット / 変更禁止：知識正本モジュール（AIDD-023所有）、ユーザー環境への書込
- 受け入れ条件：
  - 配布物は正本から決定論的に生成でき、再実行で不要な差分が生じない。
  - 有効な知識のみを対象scopeへ出力し、訂正・無効化・削除が次回生成に反映される。
  - AT-11・14相当の一時環境テストで新規セッション向けの形式とscope隔離を確認し、実環境変更を行わない。
- 検証コマンド / 想定する結果 / 証拠の保存先：`PYTHONPATH=src python3 -m unittest tests.memory.<対象モジュール>` / 対象AT成功 / チケット記録。
- ユーザー承認が必要な判断 / 既存の承認：自動利用方針は承認済み。実ユーザーディレクトリへのセットアップ・上書きは本チケットで行わない。

## 段階

- [x] 計画
- [ ] 実装
- [ ] テスト
- [ ] レビュー
- [ ] バージョン更新
- [x] 統合確認
- [ ] 届ける
- [ ] 動作確認

## 作業・検証の結果

- project 範囲のみを対象に、CONTEXT.md・技能ファイル・manifest を決定論的な bytes として生成。実環境への書込みなし。
- global は適格性判定未実装のため対象外。scope・訂正・無効化・skill 出力を含む対象2試験が成功。実セッション読込と global は未検証。
- 独立レビュー MAJOR 3件：global 未対応、skill ID のパス越境、一時環境での新規セッション形式と読込の証拠不足。第2周再レビューで path・一時読込・Codex 参照行は解消、global 依存の MAJOR 1件は残存。実 Codex / Claude セッションは未検証。
- 統合確認：当初502件中1件がテスト間の import 汚染で失敗。配布テストを隔離し、再実行した `./check.sh` は502件成功。保護対象 `tests/memory/test_cli.py` の未コミット変更を含むため HEAD 単独では再現できない。

未着手。

## 延期した確認

ユーザー環境での導入はOD-06の判断と専用チケットまで延期。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-21 | 起票 → BACKLOG | Manager | 正本から新規セッションへ知識を届ける |
| 2026-11-22 | BACKLOG → READY → IN_PROGRESS | Manager | オーナー指示と AIDD-023 完了により、一時環境限定の配布処理を委任 |
| 2026-11-22 | IN_PROGRESS → IN_REVIEW | Manager | project 限定の生成・対象2試験を実施。独立レビュー待ち |
| 2026-11-22 | IN_REVIEW → IN_PROGRESS | Manager | 独立レビュー MAJOR 3件。安全な path と一時環境読込の修正へ。global は AIDD-030 待ち |
| 2026-11-22 | IN_PROGRESS → IN_REVIEW | Manager | path 検証と一時読込試験を追加し対象3試験成功。global と実セッションは未検証 |
| 2026-11-22 | IN_REVIEW → IN_PROGRESS | Manager | 再レビューで Codex 向け形式の一時読込と global 対応が未達。第2周修正は Codex 形式に限定 |
| 2026-11-22 | IN_PROGRESS → IN_REVIEW | Manager | Codex 参照行と一時読込試験を追加し対象3試験成功。第2周再レビュー待ち |
| 2026-11-22 | IN_REVIEW → IN_PROGRESS | Manager | 第2周再レビューで global 依存の MAJOR 1件が残存。統合確認502件中1件が新モジュール import 状態により失敗 |
| 2026-11-22 | IN_PROGRESS → BLOCKED | Manager | テスト間汚染を修正し全502件成功。global 判定・配布は AIDD-030 待ち、実セッション読込は未検証 |
| 2026-11-24 | BLOCKED → BACKLOG | Manager | 安全境界をスコープ外とするオーナー決定 project 部分は実装済み global 配布は v0 の後に再検討 |
| 2026-11-24 | BACKLOG → 取り下げ | Manager | project 部分は実装済みで 043 が使用 global は v0 の後に新しく起票 |

## 完了判定

生成結果・一時環境での読込・scope隔離の証拠 / 独立レビュー / 実環境導入が未実施であること。
