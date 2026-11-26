# AIDD-015：review 保存境界と provider 設定を整える（m14・m15）

- Status：DONE
- Type：feature
- 重さ：normal
- Manager：親セッション
- Implementer / Reviewer（別の担当）：Manager が割当
- 関連する仕様 / 依存するチケット：詳細設計 §4・§5.1・§10、AIDD-011。AIDD-004 の m14・m15。P2
- 目的 / 現状と期待する動作：`review/` と `orchestrator.py` の責務矛盾を解消し、Provider のテキスト入出力境界、fake provider、tier 別 model、`nice` と `daily_token_budget` の根拠、HOME の権限を仕様と実装で一致させる。
- 非対象：実 LLM provider の導入・呼出、料金枠・提供元選定、外部送信。
- 変更可のファイル / 変更禁止のファイル：変更可 `src/cos_memory/config.py`・P2 review/orchestrator 新規実装・`src/cos_memory/__init__.py`・関連テスト・詳細設計同期・本チケット。その他は変更禁止。DB 書込は store の正規経路を維持。
- 受け入れ条件：
  - review 層はテキスト入出力の結果を返し、orchestrator が検証した後に正規 store 経由で保存する契約が実装と詳細設計で一致する。
  - `none` と決定論的な `fake` が利用でき、tier 別 model 設定の形式と未設定時の扱いが文書化・テストされる。
  - `nice` / `daily_token_budget` の単一の設定根拠と AI_COMPANION_HOME の安全な権限扱いを定義し、設定検証テストがある。
- 検証コマンド / 想定する結果 / 証拠の保存先：config/review の対象テストを実行。fake のみで Provider 実呼出がないことを確認し本チケットに記録。
- ユーザー承認が必要な判断 / 既存の承認：OD-04 の提供元・予算の決定は未承認。実 provider を設定・接続せず、必要になった時点で OD-04 を WAITING_DIRECTOR にして質問する。設定契約だけでは料金・提供元を確定しない。

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [x] バージョン更新
- [x] 統合確認
- [x] 届ける（このコミットに含める）
- [ ] 動作確認（対象外：CLI に GUI がなく、fake provider と一時 DB の動作確認で代替）

## 作業・検証の結果

詳細設計 §4・§5.1・§10・§13.2 の境界に沿って実装。config は `nice` の 0..19、provider `none/fake`、tier model 3種、budget・入力上限の型を検証する。HOME は実ディレクトリ・現在ユーザー所有・mode 0700 を要求し、init で新規作成時のみ作成権限を適用。review Provider は text-in/text-out の `FakeProvider` と none のみで、orchestrator は raw text の検証後に保存コールバックを実行し、未設定・不正応答は保存しない。`__version__` を 0.2.0 に更新。OD-04 は未決のまま。

対象確認：`PYTHONPATH=src python3 -m unittest tests.memory.test_review_provider tests.memory.test_config tests.memory.test_cli` — 59 tests 成功。fake 以外の provider 生成を拒否、none の no-call、複数 review job で `os.nice` を一度だけ呼ぶことを確認。テストではプロセス優先度変更を mock 化。`git diff --check` 成功。実 provider 呼出は存在せず未実施。

状態遷移：2026-11-20 BACKLOG → IN_PROGRESS → IN_REVIEW（親 Manager 委任・設計同期・実装・対象テスト）。

## 延期した確認

独立レビュー・統合確認・成果物確認は Manager バッチ後段で実施。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| nice-apply | MAJOR | `general.nice` が設定検証だけで review 開始時に適用されていない | orchestrator が最初の有効な review 開始時に一度だけ `os.nice(config.nice)` を適用。2 job の呼出回数テスト追加 | 独立再レビューで MAJOR/BLOCKER なし | 1 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-20 | BACKLOG → IN_PROGRESS | 担当サブエージェント | 親 Manager 委任 |
| 2026-11-20 | IN_PROGRESS → IN_REVIEW | 担当サブエージェント | 詳細設計同期・config/review/cli 実装・対象テスト成功 |
| 2026-11-20 | IN_REVIEW → DONE | Manager | 独立レビュー MAJOR/BLOCKER なし、受入条件を対象テストで確認 |

## 完了判定

受け入れ条件：設定検証・fake/none Provider 境界・validate-before-save と review 開始時の単回 niceness 適用を実装し対象59テストで確認。独立レビュー MAJOR/BLOCKER なし、統合確認 `./check.sh` 453件成功。残るリスク：日次 budget 200,000 の実利用適合は未検証。OD-04 の実 provider/費用上限は未決で実接続はチケット非対象。
