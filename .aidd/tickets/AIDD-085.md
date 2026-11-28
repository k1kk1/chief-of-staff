# AIDD-085：cos から既存コマンドを呼ぶ

- Status：DONE / Type：feature / 重さ：normal
- Manager：Pi / Implementer：aidd_dev_mid / Reviewer：aidd_reviewer
- 仕様：`docs/orchestrator/cos-command-detailed-design.md` §2・8（順1）
- 目的：新しい振分け入口で既存 Memory・Orchestrator の CLI を呼び出す
- 所有範囲：`src/cos_command/` の dispatcher・入口、対象テスト。`pyproject.toml` は AIDD-091 で扱う
- 制約：旧 CLI・hook・launchd を壊さず再登録しない。本番DB・モデル・外部ホストをテストで呼ばない
- 受け入れ条件：
  1. 各verb・引数・終了値の委譲と `cos knowledge reject` の旧トップレベル `judge-reject` への変換を Mock で確認
  2. 旧 Python module CLI の互換テストと対象テストが成功
  3. 独立レビュー・`./check.sh` 成功、コミットと成果物を届ける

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

dispatcher と module 入口を実装、対象7件・全801件成功。独立レビュー重大指摘0件。restart は089、setup・launch拡張は090まで未対応を非0で明示。

## 延期した確認

なし

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | BACKLOG → READY | Manager | 設計を受け実装順1として起票 |
| 2026-11-28 | READY → IN_PROGRESS | Manager | 実装担当へ委任 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 対象7件成功 |
| 2026-11-28 | IN_REVIEW → DONE | Manager | 独立レビュー重大指摘0件・全801件成功 |

## 完了判定

対象範囲を確認。後続の host・restart・setup・launch と bin/cos は未実装。
