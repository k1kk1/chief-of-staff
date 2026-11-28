# AIDD-090：cos から設定し知識付きで作業を始める

- Status：DONE / Type：feature / 重さ：normal
- 依存：AIDD-085・086
- 仕様：`docs/orchestrator/cos-command-detailed-design.md` §2・8（順6）
- 所有範囲：`src/cos_command/dispatcher.py`、setup adapter、関連テスト
- 目的：cos setup・launch・Memory alias を既存入口へ統合する
- 制約：既存設定・DB・hook・launchd を保護し、再登録しない。PATH配置先など未決事項は根拠を確認し必要時に質問
- 受け入れ条件：
  1. setup の既存ファイル保持・部分失敗後の再開を一時環境で確認
  2. launch の `--` 以降と全 Memory alias の引数・終了値を Mock で確認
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

setup・launch・Memory alias を接続。対象17件成功（担当報告）。PATH 配置と log verb は未対応。独立レビュー重大指摘0件、`./check.sh` 全863件成功。setup は一時環境、launch は Mock で確認。

## 延期した確認

既存フック・launchdの再登録は実施しない。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | BACKLOG → READY | Manager | 設計を受け実装順6として起票 |
| 2026-11-28 | READY → IN_PROGRESS | Manager | 実装担当へ委任 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 実装返却・対象17件成功 |
| 2026-11-28 | IN_REVIEW → DONE | Manager | 独立レビュー重大指摘0件・全863件成功 |

## 完了判定

対象範囲を確認。実ホスト・本番DB は未検証。PATH 配置は未決、log verb は未対応。
