# AIDD-087：Orca で管理役と作業役を起動する

- Status：DONE / Type：feature / 重さ：normal
- 依存：AIDD-086
- 仕様：`docs/orchestrator/cos-command-detailed-design.md` §4・8（順3）
- 所有範囲：`src/cos_command/hosts/`、`src/cos_orchestrator/start.py`、関連テスト
- 目的：既存 Orca 起動を host adapter に移し、既存の起動と名前付けを保つ
- 制約：結果不明時は自動再起動しない。テストで外部ホストを起動しない
- 受け入れ条件：
  1. launch・read・name 契約と既存の argv・rename 失敗を Mock で確認
  2. 結果不明時に再起動しないことと旧入口の回帰を確認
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

Orca adapter と旧入口の接続を実装。対象31件成功（担当報告）。独立レビュー BLOCKER・MAJOR 0件。`./check.sh` 全819件成功。Mock による旧入口と起動・命名・不明時の動作確認済み。軽微な3指摘は台帳に記録。

## 延期した確認

実ホストは明示承認がある場合のみ確認。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | BACKLOG → READY | Manager | 設計を受け実装順3として起票 |
| 2026-11-28 | READY → IN_PROGRESS | Manager | 実装担当へ委任 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 実装返却・対象31件成功 |
| 2026-11-28 | IN_REVIEW → DONE | Manager | 独立レビュー重大指摘0件・全819件成功 |

## Pi Manager の起動条件（AIDD-098）

- Pi の AIDD 親 Manager を起動するときは `.aidd/scripts/pi-manager.sh` を使い、`/skill:aidd-dev-pi` を必ず指定する。汎用 Orca 起動だけではスキル読込を保証しない。

## 完了判定

対象範囲を確認。実 Orca 起動は未検証。
