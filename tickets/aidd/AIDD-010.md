# AIDD-010：許可 project が空でも status を動かす

- Status：IN_PROGRESS
- Type：bugfix
- 重さ：light（軽微）
- Manager：親セッション
- Implementer / Reviewer：status_light / Manager の簡易レビュー
- 関連する仕様 / 依存するチケット：詳細設計 §5・§12.1
- 目的 / 現状と期待する動作：許可 project のない有効な設定でも読み取り専用の `status` を実行できる。
- 非対象：`discover`・`ingest` 等における project 必須条件の変更。
- 変更可のファイル / 変更禁止のファイル：`src/ai_companion/cli.py`、`tests/test_status.py`、本チケット。その他は変更しない。
- 受け入れ条件：空 project 設定で `status` が成功する。その他のコマンドの project 制約を維持する。
- 検証コマンド / 想定する結果 / 証拠の保存先：`PYTHONPATH=src python3 -m unittest tests.test_status` が成功。
- ユーザー承認が必要な判断 / 既存の承認：なし（Manager 委任済み）。

## 段階

- [x] 修正
- [x] 簡易確認
- [ ] レビュー
- [ ] 統合確認
- [ ] 届ける

## 作業・検証の結果

- `status` の設定読込だけ `require_projects=False` とし、空設定の CLI 回帰テストを追加。
- 簡易確認は `PYTHONPATH=src python3 -m unittest tests.test_status`。

## 延期した確認

- 統合確認・届けるは light バッチ末尾で Manager が実施。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-19 | BACKLOG → IN_PROGRESS | Manager | 実装を委任 |

## 完了判定

受け入れ条件 / 確認の証拠 / 重大指摘0件 / 独立レビュー / 延期した確認の記録 / 文書の同期 / 残るリスク：レビュー・統合確認待ち。
