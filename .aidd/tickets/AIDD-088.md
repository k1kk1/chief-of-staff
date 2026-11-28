# AIDD-088：端末・herdr・バックグラウンドでエージェントを起動する

- Status：DONE / Type：feature / 重さ：normal
- 依存：AIDD-087
- 仕様：`docs/orchestrator/cos-command-detailed-design.md` §3・4・8（順4）
- 所有範囲：`src/cos_command/hosts/`、`src/cos_command/agents.py`、関連テスト
- 目的：herdr・here・background を既存 Orca と同じ host 操作で利用する
- 制約：実CLI引数を read-only help 等で確認し、未確認のものは接続しない。外部実起動は事前承認なしに行わない
- 受け入れ条件：
  1. 用途に対応する起動・読み取り・命名と未対応の拒否を Mock で確認
  2. agent CLI の入力・返却・失敗と結果不明時の重複起動回避をテスト
  3. 独立レビュー・`./check.sh` 成功、コミットし届ける

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [ ] バージョン更新（対象外：統合後に更新）
- [x] 統合確認
- [x] 届ける
- [x] 動作確認

## 作業・検証の結果

herdr・here・background adapter と agent registry を実装、対象25件成功（担当報告）。herdr の codex 以外の kind と rename は未確認のため拒否。独立レビュー BLOCKER 0・MAJOR 2（起動後の非0終了の扱い、Hermes 対話引数の確認根拠）。非0終了を UNKNOWN に変更し、Hermes 対話引数を `hermes chat --help` で確認。対象25件成功（担当報告）。独立再レビュー重大指摘0件、`./check.sh` 全832件成功。動作は Mock で確認。

## 延期した確認

未確認のCLI接続は確認できるまで保留。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | BACKLOG → READY | Manager | 設計を受け実装順4として起票 |
| 2026-11-28 | READY → IN_PROGRESS | Manager | 実装担当へ委任 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 実装返却・対象25件成功 |
| 2026-11-28 | IN_REVIEW → IN_PROGRESS | Manager | 重大指摘2件を修正 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 修正返却・対象25件成功 |
| 2026-11-28 | IN_REVIEW → DONE | Manager | 独立再レビュー重大指摘0件・全832件成功 |

## 完了判定

Mock の対象範囲を確認。実ホスト・実 agent は未検証、未確認操作は拒否。
