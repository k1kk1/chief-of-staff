# AIDD-015：review 保存境界と provider 設定を整える（m14・m15）

- Status：BACKLOG
- Type：feature
- 重さ：normal
- Manager：親セッション
- Implementer / Reviewer（別の担当）：Manager が割当
- 関連する仕様 / 依存するチケット：詳細設計 §4・§5.1・§10、AIDD-011。AIDD-004 の m14・m15。P2
- 目的 / 現状と期待する動作：`review/` と `orchestrator.py` の責務矛盾を解消し、Provider のテキスト入出力境界、fake provider、tier 別 model、`nice` と `daily_token_budget` の根拠、HOME の権限を仕様と実装で一致させる。
- 非対象：実 LLM provider の導入・呼出、料金枠・提供元選定、外部送信。
- 変更可のファイル / 変更禁止のファイル：変更可 `src/ai_companion/config.py`・P2 review/orchestrator 新規実装・`src/ai_companion/__init__.py`・関連テスト・詳細設計同期・本チケット。その他は変更禁止。DB 書込は store の正規経路を維持。
- 受け入れ条件：
  - review 層はテキスト入出力の結果を返し、orchestrator が検証した後に正規 store 経由で保存する契約が実装と詳細設計で一致する。
  - `none` と決定論的な `fake` が利用でき、tier 別 model 設定の形式と未設定時の扱いが文書化・テストされる。
  - `nice` / `daily_token_budget` の単一の設定根拠と AI_COMPANION_HOME の安全な権限扱いを定義し、設定検証テストがある。
- 検証コマンド / 想定する結果 / 証拠の保存先：config/review の対象テストを実行。fake のみで Provider 実呼出がないことを確認し本チケットに記録。
- ユーザー承認が必要な判断 / 既存の承認：OD-04 の提供元・予算の決定は未承認。実 provider を設定・接続せず、必要になった時点で OD-04 を WAITING_DIRECTOR にして質問する。設定契約だけでは料金・提供元を確定しない。

## 段階

- [ ] 計画
- [ ] 実装
- [ ] テスト
- [ ] レビュー
- [ ] バージョン更新
- [ ] 統合確認
- [ ] 届ける
- [ ] 動作確認（対象外：CLI に GUI がなく、fake provider と一時 DB の動作確認で代替）

## 作業・検証の結果

未着手

## 延期した確認

未着手

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|

## 完了判定

受け入れ条件 / 確認の証拠 / 重大指摘0件 / 独立レビュー / 延期した確認の記録 / 文書の同期 / 残るリスク：未着手
