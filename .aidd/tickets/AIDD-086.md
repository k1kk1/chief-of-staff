# AIDD-086：用途に応じたホストを選ぶ

- Status：DONE / Type：feature / 重さ：normal
- 依存：AIDD-085
- 仕様：`docs/orchestrator/cos-command-detailed-design.md` §3・5・8（順2）
- 所有範囲：`src/cos_command/config.py` と関連テスト
- 目的：CLI・project・用途別・default の優先順でホストを選ぶ
- 制約：既定 orca、start/delegate 非対応組合せは起動前に拒否。外部作用なし
- 受け入れ条件：
  1. 優先順・未知値・用途不可を一時設定と表駆動 Mock で確認
  2. 既存設定互換を対象テストで確認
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

実装担当 ctx_e9b6d4cf2c86 が返却。対象テスト4件成功（Manager が再確認）。独立レビュー BLOCKER 0・MAJOR 1（既存 [agents] 設定を拒否）。互換修正と回帰テスト追加後、対象6件成功。独立再レビュー BLOCKER・MAJOR 0件。`./check.sh` 全807件成功。設定例を読み start・delegate とも orca を返すことを確認。host 選択の CLI 接続は後続。

## 延期した確認

なし

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | BACKLOG → READY | Manager | 設計を受け実装順2として起票 |
| 2026-11-28 | READY → IN_PROGRESS | Manager | 実装担当へ委任 |
| 2026-11-28 20:07 +0900 | IN_PROGRESS → IN_REVIEW | Manager | 実装返却・対象4件成功 |
| 2026-11-28 20:10 +0900 | IN_REVIEW → IN_PROGRESS | Manager | 既存 agents 設定互換の重大指摘を修正 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 互換修正返却・対象6件成功 |
| 2026-11-28 | IN_REVIEW → DONE | Manager | 独立再レビュー重大指摘0件・全807件成功 |

## 完了判定

対象範囲を確認。CLI 接続・実ホスト起動は後続。
