# AIDD-014：review job の lease/retry と skill_patch の安全性を整える（m12）

- Status：DONE
- Type：feature
- 重さ：normal
- Manager：親セッション
- Implementer / Reviewer（別の担当）：Manager が割当
- 関連する仕様 / 依存するチケット：詳細設計 §6.2・§10.2〜10.3、AIDD-011/012。AIDD-004 の m12。P2/P3
- 目的 / 現状と期待する動作：設計上の job step が `retry_wait` と期限切れ `leased` を回収しない点、LLM 呼出中の重複 lease、skill_patch 全文の read-before-write と入力上限の不整合を解消する。
- 非対象：P3 Curator の自動配布・復元手順、OD-04 の実 provider 選定。
- 変更可のファイル / 変更禁止のファイル：変更可 `src/cos_memory/review/`・job orchestration/store の必要箇所・関連テスト・詳細設計同期・本チケット。その他は変更禁止。DB 書込は正規 store 経由を維持。
- 受け入れ条件：
  - 実行対象判定が期限到来した `retry_wait` と期限切れ lease を扱い、同一ジョブの二重実行を防ぐ振る舞いがテストされる。
  - LLM 呼出中に DB ロックを保持せず、プロセス停止後も lease の期限に基づいて回復できる。
  - `skill_patch` は基底版を確認する read-before-write 契約と候補入力上限が一致し、切り詰めで更新対象を曖昧にしない。
- 検証コマンド / 想定する結果 / 証拠の保存先：対象 job/store テストを実行。固定 fake provider のみ使用し、証拠を本チケットに記録。
- ユーザー承認が必要な判断 / 既存の承認：Provider 実接続は OD-04 を WAITING_DIRECTOR で決定するまで禁止。状態遷移・同時実行契約が詳細設計に明記されていない場合、互換性を決め打ちせず Manager へ戻す。

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [x] バージョン更新（AIDD-015 の batch 共通 `__version__` 更新を適用）
- [x] 統合確認
- [x] 届ける（このコミットに含める）
- [ ] 動作確認（対象外：CLI に GUI がなく、fake provider と一時 DB の動作確認で代替）

## 作業・検証の結果

詳細設計 §6.2・§10.2〜10.3 に従い実装。schema v2 は既存 review_jobs に nullable `lease_token` を追加する。claim は queued/due retry/expired lease を短い条件付き書込 transaction で取り、新 token で旧 worker を fence する。Provider 呼出中は transaction を保持せず heartbeat で lease を延長し、完了時は現行 token の確認・候補保存・completed 遷移を同一 transaction にする。失敗は種別コードだけを記録し、2^attempt 分 backoff、5回で quarantine。

`skill_patch` は現行 published 版と全文を正規 store から読み、基底版を含む完全な入力を作る。基底なし/読込不能は Provider を呼ばず retry_wait、基底全文 8,000 文字超または完全入力の推定が `review_max_input_tokens` 超なら Provider を呼ばず quarantine とした。保存時にも同じ transaction 内で `base_version` を再確認し、候補は上限を超える場合に切り詰めず拒否する。運用復旧可能な基底未存在は既定 backoff で最大5回まで再試行する方針を設計に記録。本文を error に保存しない。

対象確認：`PYTHONPATH=src python3 -m unittest tests.memory.test_review_jobs tests.memory.test_review_provider tests.memory.test_store tests.memory.test_cli tests.memory.test_harness` — 75 tests 成功。並行 claim 1件、期限切れ lease 再取得/fencing、heartbeat と Provider 中の別 DB write、retry/backoff・上限 quarantine、skill_patch 入力/保存版検査、JSON parse/未知キー/型違反の quarantine を確認。`git diff --check` 成功。実 provider は未使用。

状態遷移：2026-11-20 BACKLOG → IN_PROGRESS → IN_REVIEW（親 Manager 委任・設計同期・実装・対象テスト）。

## 延期した確認

統合確認・独立レビュー・成果物確認は Manager バッチ後段で実施。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| m12 | 重大指摘なし | lease/retry と skill_patch 契約の初回レビュー | 修正不要 | Manager 報告：重大指摘なし | 0 |
| output-validation | MAJOR | orchestrator が pure validator の JSON/schema/type 例外を retry に分類していた | validation 呼出だけを囲み、現行 lease token の fenced quarantine に分類。一時的 Provider 失敗は retry のまま | 独立再レビューで MAJOR/BLOCKER なし | 1 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-20 | BACKLOG → IN_PROGRESS | 担当サブエージェント | 親 Manager 委任 |
| 2026-11-20 | IN_PROGRESS → IN_REVIEW | 担当サブエージェント | 詳細設計同期・lease/retry/skill_patch 実装・対象75テスト成功 |
| 2026-11-20 | IN_REVIEW → DONE | Manager | 独立レビュー MAJOR/BLOCKER なし、受入条件を対象テストで確認 |

## 完了判定

受け入れ条件：lease/retry/fencing・呼出中の transaction 不保持・skill_patch read-before-write と stale 拒否、validation failure quarantine を実装し、対象75 tests で確認。独立レビュー MAJOR/BLOCKER なし、統合確認 `./check.sh` 453件成功。残る制約：再試行の時間基準と Provider timeout は詳細設計どおり `2^attempt` 分と lease 未満。実 Provider は OD-04 未決のため未接続（チケット非対象）。
