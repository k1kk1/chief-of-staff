# AIDD-047：`learn` がオーナーの発話と最終報告から知識を作る

- Status：DONE
- Type：bugfix
- 重さ：normal
- Manager：Claude Code の親セッション
- Implementer / Reviewer（別の担当）：aidd_dev_mid / aidd_reviewer
- 関連する仕様 / 依存するチケット：詳細設計 §8.4・§8.5 AIDD-042・046
- 目的：モデルに渡す要約にオーナーの発話と最終報告を入れる
- 現状（実 DB の要約47件）：目的が空31件・訂正が空44件・失敗と学びは全件空 参照番号が平均約2,400字で作業内容は約860字 Orca 経由の Claude の発話は保存0件
- 非対象：安全境界・モデル品質・知識の質の評価・Codex の新形式・Pi のログ・失敗の種類の記録・既存 DB の学習待ちの移行
- 変更可のファイル / 変更禁止のファイル：変更可 `scripts/fixtures/evaluate_triage.py`・`src/ai_companion/adapters/`・`src/ai_companion/compress/`・`src/ai_companion/store/digests.py`・`src/ai_companion/learn.py`・`src/ai_companion/review/rules/`・関連テスト / 変更禁止 その他
- 受け入れ条件：
  - Orca 経由（`promptSource` が sdk で origin なし）の Claude の発話が `user_message` として取り込まれる
  - `learn` がモデルに渡す入力に 発話・最終報告・操作・失敗件数が入り 参照番号と常に空の欄は入らない（参照番号は DB に残す）
  - 意味のある発話を含む区間が候補になり 発話のない区間より先に `learn` の対象になる
- 検証：対象の単体テスト（受け入れ条件ごとに1〜3件）と Mock の自動 E2E は既存の1本を更新
- 承認：2026-11-24 オーナー「はい」

## 段階

- [x] 再現・原因特定
- [x] 修正
- [x] 回帰テスト
- [x] レビュー
- [x] バージョン更新（0.5.0）
- [x] 統合確認
- [x] 届ける
- [x] 動作確認（Mock の自動 E2E と実ログの定量計測）

## 作業・検証の結果

- 定量計測（実ログを一時 DB に取込 モデルなし）：要約146件 発話あり115件・最終報告あり140件・両方空0件 このセッションの発話17件 最大3,998字
- レビュー：BLOCKER 0件・MAJOR 0件・MINOR 2件（対応不要）
- 全件：検証コードの削除後 602件中4件失敗（パーサの版の期待値）→ 版の文字列だけ更新 → 602件成功 版の期待値の更新は未レビュー
- 対象143件中 失敗は削除承認済みの `test_synthetic_generated_knowledge_demo` の2件だけ
- 既存 DB は退避し 新しい DB に先頭から取り込む（パーサの更新後の再取込は旧イベントが残り 要約が二重になるため 将来の更新では既知の問題）

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-24 | 起票 → READY → IN_PROGRESS | Manager | オーナー承認 046 完了 aidd_dev_mid へ委任 |
| 2026-11-24 | IN_PROGRESS → IN_REVIEW | Manager | 実装返却 |
| 2026-11-24 | IN_REVIEW → DONE | Manager | 独立レビュー BLOCKER・MAJOR 0件 全件602件成功 |

## 完了判定

受け入れ条件3つを対象テスト・自動 E2E・レビューで確認 実際のモデルは未検証
