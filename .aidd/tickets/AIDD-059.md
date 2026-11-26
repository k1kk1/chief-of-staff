# AIDD-059：README・`--help`・`AGENTS.md` から今できる操作が分かる

- Status：DONE
- Type：docs
- 重さ：normal
- Manager：Pi の親 Manager（`aidd-pi-manager-20261125`）
- Implementer / Reviewer（別の担当）：aidd_dev_junior / aidd_reviewer
- 関連する仕様 / 依存するチケット：README / AGENTS.md / AIDD-044
- 目的 / 現状と期待する動作：README と `--help` は「P1：取込まで」 `AGENTS.md` の現状は「実装・テストは未作成」「予定…未確認」 README の詳細設計の版は v1.1（本文は v1.5）→ 現在の機能に合わせる
- 非対象：仕様の変更・キット由来の `aidd:defaults` 区間・文書の構成の変更
- 変更可のファイル / 変更禁止のファイル：変更可 `README.md`・`AGENTS.md`（「プロジェクト固有」だけ）・`src/ai_companion/cli.py` と `__init__.py` の説明文 / 変更禁止 その他 着手は `main` の `README.md`・`AGENTS.md` の未コミット差分がコミットされた後
- 受け入れ条件：
  - README・`--help`・`__init__.py` に「P1：取込まで」が残らない（`grep` で0件）
  - `AGENTS.md` の現状と「段階の実行方法」が実際のコマンド（`./scripts/check.sh` など）に一致する
  - README の文書の版が各文書の冒頭の版と一致する
- 検証コマンド：`grep -rn "P1：取込まで" README.md src/ai_companion/cli.py src/ai_companion/__init__.py` が0件 `./scripts/check.sh`
- 承認：2026-11-25 オーナー「作業自体はPiのマネージャーセッションが担当する手筈なのでチケット化」 push は未承認

## 段階

- [x] 執筆
- [x] 内容レビュー
- [x] 同期確認

## 作業・検証の結果

執筆（89a5066）と版表記の修正（bbc205a）を完了。旧表現の grep は0件、文書版を照合。`./scripts/check.sh` は728件成功（ResourceWarning あり）。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R1 | MAJOR | README の3文書の版が冒頭と不一致 | bbc205a で同期 | 再レビュー重大指摘0件 | 1 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-25 | 起票 → READY | Claude Code のレビューセッション | オーナー指示 |
| 2026-11-26 20:58 JST | READY → IN_PROGRESS | Pi Manager | 対象ファイルの未コミット差分がないことを確認し委任 |
| 2026-11-26 | IN_PROGRESS → IN_REVIEW | Pi Manager | 執筆と簡易確認の返却を受領 |
| 2026-11-26 | IN_REVIEW → IN_PROGRESS | Pi Manager | README の文書版の不一致を修正 |
| 2026-11-26 | IN_PROGRESS → IN_REVIEW | Pi Manager | 版表記の修正と照合の返却を受領 |
| 2026-11-26 | IN_REVIEW → DONE | Pi Manager | 独立再レビュー重大指摘0件、全728件成功 |
