# AIDD-008：README に実行方法を追加

- Status：DONE
- Type：docs
- 重さ：light
- Manager：/root
- Implementer / Reviewer（別の担当）：docs_light / aidd_reviewer
- 関連する仕様 / 依存するチケット：`AGENTS.md` の「段階の実行方法」・詳細設計 §5・§11〜§14 / AIDD-006・007
- 目的 / 現状と期待する動作：README が設計資料パッケージの説明に留まり、実装済み CLI の初期化・設定・実行方法を案内していない
- 非対象：CLI の仕様変更、インストール手段や依存の追加
- 変更可のファイル / 変更禁止のファイル：変更可：`README.md`、本チケット / 変更禁止：コード・他のチケット・台帳
- 受け入れ条件：
  - Python 3.11 以上での CLI 起動例が記載される
  - init 後に許可 project を設定し discover/ingest または run を使う流れが記載される
- 検証コマンド / 想定する結果 / 証拠の保存先：`PYTHONPATH=src python3 -m ai_companion --help` / コマンド一覧表示 / 返却に記録
- ユーザー承認が必要な判断 / 既存の承認：なし

## 段階

- [x] 修正
- [x] 簡易確認
- [x] レビュー
- [x] 統合確認
- [x] 届ける

## 作業・検証の結果

- README に CLI の初期化、許可 project の設定、実行、status の手順を追記。
- 簡易確認：`PYTHONPATH=src python3 -m ai_companion --help` は終了コード 0 でコマンド一覧を表示 `git diff --check` は問題なし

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

独立レビューで BLOCKER・MAJOR 0件。`./scripts/check.sh` は 410 件成功。成果物は作業ツリー。実機・長時間確認は未検証。
