# AIDD-063：`ct ingest` で管理役の会話を取り込み `ct expand` で葉から元の発言まで読める

- Status：IN_PROGRESS
- Type：feature
- 重さ：normal
- Manager：Claude Code の親セッション
- Implementer / Reviewer（別の担当）：aidd_dev_mid / aidd_reviewer
- 関連する仕様 / 依存するチケット：会話木の詳細設計 CT-DD-01・02・03（モデルを使わない部分）・05（展開）・07（CT-IMPL-01） / AIDD-060〜062
- 目的 / 現状と期待する動作：管理役の会話を辿る操作がない → 取り込んだ会話を連番と葉にし 葉から元の発言まで読める
- 非対象：モデルでの要約と `ct build`（CT-IMPL-02）・view と `index.md`（03）・検索と振り分け（04）・`ct origin`（05）・`ct sync` と schedule（06）・`ct source adopt`・`--project` の省略（03）・本番 DB と本番設定への適用
- 変更可のファイル / 変更禁止のファイル：変更可 `src/ai_companion/conversation/`（新規）・`store/migrate.py`・`cli.py`・`config.py`・`__init__.py`（版 0.10.0）・`tests/test_ct_*.py`（新規）・`tests/` の schema 版を固定した既存テスト・会話木の詳細設計 / 変更禁止 `README.md`・`AGENTS.md`・その他
- 作業場所：worktree `~/orca/workspaces/chief-of-staff/aidd-063`（`k1kk1/aidd-063`）`main` は朝7時の `learn` とフックが直接使うため 本番適用の承認まで統合しない
- 受け入れ条件：
  - `ct ingest` を2回実行しても項目が増えず 連番が 0 から欠番なし（重複・圧縮の要約・対象外のセッションを除く）
  - `ct expand --id N --size 1` が葉の1行と元の発言を表示し 元の発言がないときは「元の発言なし」を表示する（Hermes の DB は書き換わらない）
  - schema 8 の DB にどのコマンドが最初に触れても 移行前の控えが1つできる 控えが作れなければ移行しない
- 検証コマンド：`PYTHONPATH=src python3 -m unittest tests.test_ct_store tests.test_ct_ingest tests.test_ct_expand` バッチ後段に `./scripts/check.sh`
- 承認：2026-11-25 オーナー「はい 進めて」 本番 DB への適用・`main` への統合・push は未承認

## 段階

- [x] 計画
- [ ] 実装
- [ ] テスト
- [ ] レビュー
- [ ] バージョン更新
- [ ] 統合確認
- [ ] 届ける
- [ ] 動作確認

## 作業・検証の結果

- 着手前の確認（読み取り専用）：本文が異なる4組の元の発言はすべて最初の行 最大バイト数の案は圧縮の要約を採るため訂正（詳細設計 v0.2）
- 引き継ぎ：AIDD-062 の N1（控えは `_open_db` の2経路の両方 `backups` がなければ作る）・N2（`test_ct_expand` は `--project` を含めない）

## 延期した確認

本番 DB への移行と実データの取込（オーナーの承認後）

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-25 | 起票 → READY → IN_PROGRESS | Claude Code の親 Manager | オーナー「はい 進めて」 |
