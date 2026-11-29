# AIDD-111：各セッションを記憶へ取り込む

- Status：IN_PROGRESS / Type：feature / 重さ：normal
- Manager：Pi / Implementer：aidd_dev_mid / Reviewer：aidd_reviewer
- 仕様：`docs/orchestrator/memory-v2.md` §6・§13 M2-1
- 目的：Pi・Claude Code・Codex・Hermes のセッションを、v2のセッション単位の記憶へ取り込む。
- 制約：実ログ・実DB・本番設定・モデル・ネットワークは使わない。既存データは削除・移行しない。実データ移行はAIDD-115で承認後に行う。
- 受け入れ条件：
  1. 合成fixtureで4形式の各セッションを別logとして同期し、再同期・追記で重複なく連番を維持する。
  2. 秘匿化した本文を `message_bodies` に保存し、重複本文を共有でき、元ログなしでも取得できる。
  3. 委任・返却とworker logの参照を合成例で結び、対応が不確実なものは未結合として残す。
- 注意：AIDD-110の明示Pi登録は移行期間の互換入口として維持し、自動同期の対応付けを推測しない。後続の木・MCPが使うデータ契約を明示する。
- 承認：2026-11-29 オーナー承認済みv2仕様の実装依頼。

## 段階

- [ ] 計画
- [ ] 実装
- [ ] テスト
- [ ] レビュー
- [ ] バージョン更新
- [ ] 統合確認
- [ ] 届ける
- [ ] 動作確認

## 作業・検証の結果

子worktree `~/orca/workspaces/chief-of-staff/AIDD-111` で実装中。合成fixture・一時DBで検証し、実DBの移行は行わない。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-29 | BACKLOG → READY | Manager | オーナー承認済みv2仕様と依存計画 |
| 2026-11-29 | READY → IN_PROGRESS | Manager | 子worktreeの担当に実装を委任 |

## 完了判定

未完了。
