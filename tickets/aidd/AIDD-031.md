# AIDD-031：人間が起動する AI による知識の不採用判定

- Status：BLOCKED
- Type：feature
- 重さ：normal
- Manager：親セッション
- Implementer / Reviewer：aidd_dev_mid / aidd_reviewer
- 関連する仕様 / 依存するチケット：AIDD-023・AIDD-030、詳細設計 §§9〜10、外部接続は AIDD-027・AIDD-029
- 目的：人間が明示的に起動した AI が知識の不採用を判定し、対象データを消さず履歴を保持する。
- 非対象：人間が起動しない自動判定、未承認の外部 Provider 接続・データ送信、物理消去。
- 変更可：`src/ai_companion/store/knowledge.py`、`src/ai_companion/review/`、`src/ai_companion/orchestrator.py`、必要最小限の明示起動の入口、関連 `tests/`。その他は事前相談。
- 受け入れ条件：
  - 人間の明示起動時だけ判定器を呼び、未起動では呼ばない。実 Provider 未設定時は安全に失敗する。
  - 判定結果の対象 ID・版・構造を検証し、不採用は既存の保持・監査・再公開防止契約で原子的に記録する。不正・古い結果は適用しない。
  - fake 判定器を使い起動・非起動・不採用・不正結果・失敗時の状態保持を対象テストで確認。実モデル接続・判定品質は未検証と明記する。
- 対象テスト：新規判定テストと関連する知識・既存テスト。
- 承認：人が起動する AI による自動判定と不採用データの保持はオーナー決定済み。外部送信条件は AIDD-027 で別途判断。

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

明示起動型の注入境界と判定結果の ID・版・構造の検証、不採用記録を実装。`judge-reject ID` を DB・WriterLock 経由で判定境界へ接続し、実判定器未設定時は安全に失敗。対象テスト50件、`./scripts/check.sh` 496件成功。独立再レビュー BLOCKER・MAJOR 0件。実 AI 判定は未実装。解除条件：利用可能な実モデル・提供元と安全な送信条件の決定、実判定器の実装・検証。

## 延期した確認

外部 Provider の実接続は AIDD-027・AIDD-029。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R-01 | MAJOR | 明示起動 CLI 不足・判定境界未接続 | CLI・ロック・判定境界を接続 | 解消、BLOCKER・MAJOR 0件 | 2 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-21 | 起票 → BACKLOG | Manager | オーナー決定を AIDD-023 から分割 |
| 2026-11-21 | BACKLOG → READY → IN_PROGRESS | Manager | AIDD-030 の不採用契約を利用し、明示起動・fake 判定の部分実装に着手 |
| 2026-11-21 | IN_PROGRESS → IN_REVIEW | Manager | 部分実装返却、対象テスト13件成功 |
| 2026-11-21 | IN_REVIEW → IN_PROGRESS | Manager | 明示起動の実入口不足の MAJOR 1件を修正 |
| 2026-11-21 | IN_PROGRESS → IN_REVIEW | Manager | CLI 入口と対象テストを追加、再レビュー待ち |
| 2026-11-21 | IN_REVIEW → IN_PROGRESS | Manager | CLI と判定境界が未接続の MAJOR 1件を修正 |
| 2026-11-21 | IN_PROGRESS → IN_REVIEW | Manager | CLI を判定境界へ接続、対象テスト50件成功 |
| 2026-11-21 | IN_REVIEW → BLOCKED | Manager | 部分差分の重大指摘は解消、実 AI 判定器・提供条件は未決 |

## 完了判定

人間の起動・AI 判定・データ保持の確認、独立レビュー、外部送信の未実施事項を記録。
