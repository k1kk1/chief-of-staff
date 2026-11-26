# AIDD-037：合成ログから project 知識還流までの縦断

- Status：DONE
- Type：feature
- 重さ：normal
- Manager：Pi
- Implementer / Reviewer：aidd_dev_mid / aidd_reviewer（別 worker）
- 関連する仕様 / 依存：`docs/ai-companion-requirements-v1.3.md`、AIDD-024 の project 部分
- 目的：固定合成ログから既存取込・triage・固定候補保存・配布・別プロセス読込を接続する
- 非対象：実データ、VM、外部送信、課金、実 LLM の品質評価、global 隔離解除、実利用環境への書込
- 変更可：`scripts/synthetic_knowledge_demo.py`、新規 `tests/test_synthetic_knowledge_demo.py`。追加が必要なら Manager に確認。既存 dirty ファイルは禁止
- 受け入れ条件：一時領域のみで繰り返せる実行コマンドと成果物を提供する
- 受け入れ条件：別プロセスで同一 project の公開済み知識と根拠を読め、他 project と失効済みを出さない
- 受け入れ条件：少数の機能テスト、独立レビュー、1回の統合確認で結果を記録する
- 検証：対象 unittest とデモ実行、バッチ末尾に `./scripts/check.sh`
- 承認：オーナーが合成データによる縦断を優先、VM・実データを保留

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [ ] バージョン更新（対象外：合成デモとテストのみ、製品版変更なし）
- [x] 統合確認
- [x] 届ける
- [x] 動作確認

## 作業・検証の結果

合成ログを既存取込・triage へ接続し固定候補を配布。別プロセスで公開知識と根拠参照を読込・表示し、除外対象2件の存在と非出力を検証。対象6件・デモ成功（実装者報告）、最終統合646件成功（2件 skip、`/tmp/aidd037-final-check.QONzVW`）。実セッション読込・実データ生成は未実施。

## 延期した確認

なし。途中の統合確認後に根拠読込の未達を発見したため、追加変更のレビュー後に最終統合確認を再実施。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R1 | MAJOR | 別 project・失効レコード未コミットで別プロセスから見えない | commit 49afa0d | 解消 | 1 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-24 | READY → IN_PROGRESS | Pi | オーナー承認の合成縦断を優先 |
| 2026-11-24 | IN_PROGRESS → IN_REVIEW | Pi | 対象6件とデモ成功の返却 |
| 2026-11-24 | IN_REVIEW → IN_PROGRESS | Pi | 独立レビュー重大指摘1件 |
| 2026-11-24 | IN_PROGRESS → IN_REVIEW | Pi | 修正と対象6件成功の返却 |
| 2026-11-24 | IN_REVIEW → IN_PROGRESS | Pi | Manager 照合で別プロセスの根拠読込が未達 |
| 2026-11-24 | IN_PROGRESS → IN_REVIEW | Pi | 根拠読込の実装・対象6件成功 |
| 2026-11-24 | IN_REVIEW → DONE | Pi | 独立レビュー重大指摘0件、最終統合成功 |

## 完了判定

合成の一時領域経路・別プロセスでの知識と根拠参照・除外対象の検証を達成。独立レビュー重大指摘0件、対象6件成功、最終統合646件成功（2件 skip）。実会話・実データ生成、モデル品質、実データ用の安全保証は未検証。実行：`PYTHONPATH=src python3 scripts/synthetic_knowledge_demo.py`。
