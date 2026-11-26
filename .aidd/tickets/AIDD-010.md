# AIDD-010：許可 project が空でも status を動かす

- Status：DONE
- Type：bugfix
- 重さ：light（軽微）
- Manager：親セッション
- Implementer / Reviewer：status_light / aidd_reviewer
- 関連する仕様 / 依存するチケット：詳細設計 §5・§12.1
- 目的 / 現状と期待する動作：許可 project のない有効な設定でも読み取り専用の `status` を実行できる。
- 非対象：`discover`・`ingest` 等における project 必須条件の変更。
- 変更可のファイル / 変更禁止のファイル：`src/cos_memory/cli.py`、`tests/memory/test_status.py`、本チケット。その他は変更しない。
- 受け入れ条件：空 project 設定で `status` が成功する。その他のコマンドの project 制約を維持する。
- 検証コマンド / 想定する結果 / 証拠の保存先：`PYTHONPATH=src python3 -m unittest tests.memory.test_status` が成功。
- ユーザー承認が必要な判断 / 既存の承認：なし（Manager 委任済み）。

## 段階

- [x] 修正
- [x] 簡易確認
- [x] レビュー
- [x] 統合確認
- [x] 届ける

## 作業・検証の結果

- `status` の設定読込だけ `require_projects=False` とし、空設定の CLI 回帰テストを追加。
- 簡易確認は `PYTHONPATH=src python3 -m unittest tests.memory.test_status`。

## 延期した確認

- なし。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-19 | BACKLOG → IN_PROGRESS | Manager | 実装を委任 |
| 2026-11-19 | IN_PROGRESS → IN_REVIEW | Manager | 修正と簡易確認の返却 |
| 2026-11-19 | IN_REVIEW → DONE | Manager | 独立レビュー・統合確認完了 |

## 完了判定

受け入れ条件 / 確認の証拠 / 重大指摘0件 / 独立レビュー / 延期した確認の記録 / 文書の同期 / 残るリスク：独立レビューで BLOCKER・MAJOR 0件。`./check.sh` は 410 件成功。成果物は作業ツリー。実機・長時間確認は未検証。
