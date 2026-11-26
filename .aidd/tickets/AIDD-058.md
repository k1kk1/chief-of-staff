# AIDD-058：`status` の隔離件数に 想定済みの Codex の記録が混ざらない

- Status：DONE
- Type：bugfix
- 重さ：normal
- Manager：Pi の親 Manager（`aidd-pi-manager-20261125`）
- Implementer / Reviewer（別の担当）：aidd_dev_mid / aidd_reviewer
- 関連する仕様 / 依存するチケット：詳細設計 §7.2・§7.4
- 目的 / 現状と期待する動作：実DBの `unknown_format` 1,928件のうち1,925件が5種（`CollabAgentToolCall` 445・`SubAgentActivity` 418・`agent_message` 414・`inter_agent_communication_metadata` 414・`FileChange` 234）で 本当に未知の形式が埋もれる → 保存せず件数だけ数える
- 非対象：5種の本文の取込・知識への利用・Claude Code の `agent-setting`（3件）
- 変更可のファイル / 変更禁止のファイル：変更可 `src/cos_memory/adapters/codex.py`・`tests/memory/test_adapter_codex.py`・詳細設計 §7.2 の表 / 変更禁止 その他
- 受け入れ条件：
  - 5種の記録は隔離されず `ingest_stats` に件数だけ入る
  - `PARSER_VERSION` を上げない（上げると再取込で同じ範囲のイベントが二重になり `triage` の区間と job が作り直される）
  - 既存の隔離は `replay --source <ID>` で解消済みになり events と job の件数は変わらない
- 検証コマンド：`PYTHONPATH=src python3 -W ignore -m unittest discover -s tests -p test_adapter_codex.py` 全件はバッチ後段
- 承認：2026-11-25 オーナー「作業自体はPiのマネージャーセッションが担当する手筈なのでチケット化」 push は未承認

## 段階

- [x] 再現・原因特定
- [x] 修正
- [x] 回帰テスト
- [x] レビュー
- [x] バージョン更新
- [x] 統合確認
- [x] 届ける
- [x] 動作確認

## 作業・検証の結果

実装 `a6fcabc`・合成 replay テスト `a3504de`・版 0.9.4 `9ef4517`。対象40件・統合667件成功、CLI 版確認成功。独立レビューは両回とも重大指摘0件。`PARSER_VERSION` は変更なし。成果物は `main` に統合済み（2026-11-25 統合後671件成功 別セッションの未コミット差分込み）。本番DBへの `replay` は未実施で、オーナーの承認後に行う。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-25 | 起票 → READY | Claude Code のレビューセッション | オーナー指示 |
| 2026-11-25 | READY → IN_PROGRESS | Pi 親 Manager | 実装に着手 |
| 2026-11-25 | IN_PROGRESS → IN_REVIEW | Pi 親 Manager | 実装と対象テスト完了 |
| 2026-11-25 | IN_REVIEW → DONE | Pi 親 Manager | 独立レビュー・合成 replay・統合確認完了 |
