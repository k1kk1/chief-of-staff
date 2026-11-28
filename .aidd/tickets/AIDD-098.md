# AIDD-098：Pi Manager と Worker の起動を再現する

- Status：DONE / Type：feature / 重さ：normal
- 目的：Pi 親 Manager の起動・スキル読込・Orca Worker の命名と統合後の片付けを再現できるようにする
- 所有範囲：`AGENTS.md`、`.pi/skills/aidd-dev-pi/`、`.aidd/scripts/pi-manager.sh` の必要箇所。チケット・台帳と実 worktree 操作は Manager
- 受け入れ条件：
  1. AGENTS に pi-manager.sh と Orca Worker・aidd-dev-pi を明記し、Pi Manager 起動で `/skill:aidd-dev-pi` を必ず渡す
  2. スキルに Worker と Manager の役割先頭の命名、統合済み・未コミットなしを確認した後の `orca worktree rm --delete-branch` を明記
  3. 独立レビュー・対象確認・文書同期を行い、条件を満たす aidd-078・079・080 のみ Manager が片付ける
- 承認：指定3 worktree の条件付き削除と push をオーナー承認済み。他の worktree は削除しない
- 制約：既存変更を保護し、強制削除・archive hooks は使わない。安全な削除条件を確認できないものは残す

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [ ] バージョン更新（対象外：運用文書・起動手順）
- [x] 統合確認
- [x] 届ける
- [x] 動作確認

## 作業・検証の結果

AGENTS・スキルを更新。pi-manager.sh は元から `/skill:aidd-dev-pi` を指定、AIDD-087 に起動条件を追記。対象 `git diff --check` 成功（担当報告）。skill-context-optimizer は見つからず未使用。独立再確認で重大指摘0件。`git diff --check`・`bash -n .aidd/scripts/pi-manager.sh` 成功。指定3 worktree は clean・main祖先・セッション done を確認し削除、3 branch も不在を確認。実 Pi 起動は未検証。

## 延期した確認

なし

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | BACKLOG → READY | Manager | オーナー承認・受入条件と所有範囲を確定 |
| 2026-11-28 | READY → IN_PROGRESS | Manager | 作業担当へ委任 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 文書変更・対象確認返却 |
| 2026-11-28 | IN_REVIEW → DONE | Manager | 独立レビュー重大指摘撤回・対象確認・承認済み3 worktree を削除 |
