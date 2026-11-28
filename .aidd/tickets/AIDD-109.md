# AIDD-109：チケットごとに子ワークスペースで作業する

- Status：DONE
- Type：feature / 重さ：normal
- Manager：Pi / Implementer：aidd_dev_mid / Reviewer：aidd_reviewer
- 目的：AIDDの実装者とレビュー担当をチケットごとのOrca子ワークスペースで起動し、親Managerの変更と混在させない。セッション名に役割を示す。
- 依存：`~/src/agent-skills` の汎用 `aidd-setup` アダプター、`.aidd/scripts/aidd-pi-worker.py`、`.aidd/scripts/pi-manager.sh`、Orca現行CLI。
- 非対象：既存の個人設定・hookの変更、本番データ・実モデル、未承認のbranchやworktreeの削除。
- 受け入れ条件：
  1. AIDD worker入口と汎用アダプターはチケットごとの子ワークスペースを明示し、レビュー担当も同じ配置とする。起動名は `Worker | <チケット> …` とする。
  2. 同一チケットの実装とレビューは成果物のコミットを共有した子ワークスペースで実施し、統合前後の確認と削除時の既存変更保護・承認条件を明記する。
  3. 合成テスト・独立レビュー・統合確認を行い、実Orca起動とタブ改名の未検証事項を記録する。
- 承認：2026-11-29 COS Orchestrator経由でオーナー承認済みと通知。不可逆な削除は対象を確認し別途承認を得る。

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [ ] バージョン更新（対象外：Memory製品コードの変更なし）
- [x] 統合確認
- [x] 届ける
- [x] 動作確認

## 作業・検証の結果

2リポジトリそれぞれの子worktreeで実装・独立レビューし統合。`aidd-pi-worker.py` は明示された子worktreeをOrcaの読取応答で検証し、main・親不明・応答不明を拒否。再レビュー重大指摘0件、合成テストと `./check.sh` 全1042件成功。汎用原本は `agent-skills` の `183fee8`（未push）。Managerのnative chatを `Pi Manager 1 | AIDD` に改名。実際のworker起動・タイトル反映・固定schema保証は未検証。両子worktree・branchは削除せず保持。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-29 | BACKLOG → READY | Manager | オーナー承認済み方針の通知 |
| 2026-11-29 | READY → IN_PROGRESS | Manager | 対象2リポジトリに子worktreeを作成し委任 |
| 2026-11-29 | IN_PROGRESS → IN_REVIEW → DONE | Manager | 独立再レビュー重大指摘0件・統合1042件・Manager名変更 |

## 完了判定

実装・独立レビュー・合成確認を完了。実worker起動とタイトル反映は未検証。子worktreeとbranchは保持。
