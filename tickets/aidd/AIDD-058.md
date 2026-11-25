# AIDD-058：`status` の隔離件数に 想定済みの Codex の記録が混ざらない

- Status：READY
- Type：bugfix
- 重さ：normal
- Manager：Pi の親 Manager（`aidd-pi-manager-20261125`）
- Implementer / Reviewer（別の担当）：aidd_dev_mid / aidd_reviewer
- 関連する仕様 / 依存するチケット：詳細設計 §7.2・§7.4
- 目的 / 現状と期待する動作：実DBの `unknown_format` 1,928件のうち1,925件が5種（`CollabAgentToolCall` 445・`SubAgentActivity` 418・`agent_message` 414・`inter_agent_communication_metadata` 414・`FileChange` 234）で 本当に未知の形式が埋もれる → 保存せず件数だけ数える
- 非対象：5種の本文の取込・知識への利用・Claude Code の `agent-setting`（3件）
- 変更可のファイル / 変更禁止のファイル：変更可 `src/ai_companion/adapters/codex.py`・`tests/test_adapter_codex.py`・詳細設計 §7.2 の表 / 変更禁止 その他
- 受け入れ条件：
  - 5種の記録は隔離されず `ingest_stats` に件数だけ入る
  - `PARSER_VERSION` を上げない（上げると再取込で同じ範囲のイベントが二重になり `triage` の区間と job が作り直される）
  - 既存の隔離は `replay --source <ID>` で解消済みになり events と job の件数は変わらない
- 検証コマンド：`PYTHONPATH=src python3 -W ignore -m unittest discover -s tests -p test_adapter_codex.py` 全件はバッチ後段
- 承認：2026-11-25 オーナー「作業自体はPiのマネージャーセッションが担当する手筈なのでチケット化」 push は未承認

## 段階

- [ ] 再現・原因特定
- [ ] 修正
- [ ] 回帰テスト
- [ ] レビュー
- [ ] バージョン更新
- [ ] 統合確認
- [ ] 届ける
- [ ] 動作確認

## 作業・検証の結果

未着手 根拠は 2026-11-25 の全体レビュー（実DBの件数を読み取り専用で集計 本番DBへの `replay` はオーナーの承認後に行う）

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-25 | 起票 → READY | Claude Code のレビューセッション | オーナー指示 |
