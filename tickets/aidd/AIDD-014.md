# AIDD-014：review job の lease/retry と skill_patch の安全性を整える（m12）

- Status：IN_REVIEW
- Type：feature
- 重さ：normal
- Manager：親セッション
- Implementer / Reviewer（別の担当）：Manager が割当
- 関連する仕様 / 依存するチケット：詳細設計 §6.2・§10.2〜10.3、AIDD-011/012。AIDD-004 の m12。P2/P3
- 目的 / 現状と期待する動作：設計上の job step が `retry_wait` と期限切れ `leased` を回収しない点、LLM 呼出中の重複 lease、skill_patch 全文の read-before-write と入力上限の不整合を解消する。
- 非対象：P3 Curator の自動配布・復元手順、OD-04 の実 provider 選定。
- 変更可のファイル / 変更禁止のファイル：変更可 `src/ai_companion/review/`・job orchestration/store の必要箇所・関連テスト・詳細設計同期・本チケット。その他は変更禁止。DB 書込は正規 store 経由を維持。
- 受け入れ条件：
  - 実行対象判定が期限到来した `retry_wait` と期限切れ lease を扱い、同一ジョブの二重実行を防ぐ振る舞いがテストされる。
  - LLM 呼出中に DB ロックを保持せず、プロセス停止後も lease の期限に基づいて回復できる。
  - `skill_patch` は基底版を確認する read-before-write 契約と候補入力上限が一致し、切り詰めで更新対象を曖昧にしない。
- 検証コマンド / 想定する結果 / 証拠の保存先：対象 job/store テストを実行。固定 fake provider のみ使用し、証拠を本チケットに記録。
- ユーザー承認が必要な判断 / 既存の承認：Provider 実接続は OD-04 を WAITING_DIRECTOR で決定するまで禁止。状態遷移・同時実行契約が詳細設計に明記されていない場合、互換性を決め打ちせず Manager へ戻す。

## 段階

- [x] 計画
- [ ] 実装
- [ ] テスト
- [ ] レビュー
- [ ] バージョン更新
- [ ] 統合確認
- [ ] 届ける
- [ ] 動作確認（対象外：CLI に GUI がなく、fake provider と一時 DB の動作確認で代替）

## 作業・検証の結果

詳細設計 §6.2・§10.2〜10.3 を更新。`queued`/due `retry_wait`/expired `leased` の条件付き claim、lease token による fencing、DB ロックを持たない呼出中の更新、再試行遷移を定義した。`skill_patch` は基底版全文の read-before-write、入力見積りが上限超過時に Provider を呼ばない規則、8,000 文字の完全候補と保存時の `base_version` 再確認を明記した。

対象差分確認：文書差分を確認。job/store 実装・対象テスト・fake Provider 実行はこの委任範囲外のため未検証。

状態遷移：2026-11-20 BACKLOG → IN_PROGRESS → IN_REVIEW（親 Manager 委任・設計同期返却）。

## 延期した確認

未着手

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| m12 | 重大指摘なし | lease/retry と skill_patch 契約の初回レビュー | 修正不要 | Manager 報告：重大指摘なし | 0 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-20 | BACKLOG → IN_PROGRESS | 担当サブエージェント | 親 Manager 委任 |
| 2026-11-20 | IN_PROGRESS → IN_REVIEW | 担当サブエージェント | 詳細設計同期・文書差分確認 |

## 完了判定

受け入れ条件：設計へ反映済み。証拠：詳細設計 §6.2・§10.2〜10.3。独立レビュー・実装・対象テスト：未実施。延期：対象 job/store テストと fake Provider の動作確認。残るリスク：lease/timeout 間の実装整合性をテストで確認する必要。
