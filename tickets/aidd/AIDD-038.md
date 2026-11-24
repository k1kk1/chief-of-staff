# AIDD-038：合成会話からモデル生成した知識の還流

- Status：DONE
- Type：feature
- 重さ：normal
- Manager：Pi
- Implementer / Reviewer：aidd_dev_mid / aidd_reviewer（別 worker）
- 目的：固定合成会話からモデルで生成した project 知識と根拠を別プロセスへ還流
- 非対象：実会話・実 DB・VM・global への配布・課金
- 受け入れ条件：同一の一時 DB 内で取込・triage・合成 digest のモデル生成・候補検証・保存を接続
- 受け入れ条件：別プロセスで project 知識と生成元と同一の根拠を表示
- 受け入れ条件：合成入力以外をモデルへ渡さず独立レビューを実施
- 実行：`PYTHONPATH=src python3 scripts/synthetic_generated_knowledge_demo.py`

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [ ] バージョン更新（対象外：合成デモのみ）
- [ ] 統合確認（対象外：独立した合成デモ追加のみ 既存経路は変更なし ユーザー指示で必要最小限）
- [x] 届ける
- [x] 動作確認

## 作業・検証の結果

- 実装者による実モデル実行：固定合成 digest から候補生成・検証・project 保存・別プロセス表示に成功
- 根拠：生成入力・保存 provenance・別プロセス参照の digest ID 一致
- 対象 unittest：3件成功（実装者報告）
- 独立レビュー `ctx_b671163a6bb4`：BLOCKER 0件・MAJOR 0件
- 未検証：ホスト OS サービス通信・実データ生成・知識の品質と実利用
- 制約：実会話・実 DB をモデルへ渡さない global 隔離を維持

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-24 | IN_PROGRESS → IN_REVIEW | Manager | 合成入力で実モデル生成と同一根拠の保存を受領 |
| 2026-11-24 | IN_REVIEW → DONE | Manager | 独立レビュー重大指摘0件 合成デモを提供 |
