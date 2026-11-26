# AIDD-045：`learn` が止まった理由を見て 上限の解除後に続きから再開できる

- Status：DONE
- Type：bugfix
- 重さ：light
- Manager：Claude Code の親セッション
- Implementer / Reviewer（別の担当）：aidd_dev_junior / aidd_reviewer
- 関連する仕様 / 依存するチケット：AIDD-042（初回利用で発生）
- 目的：Pi の失敗の理由を表示し 利用上限では job を消費せずに止まる
- 現状：初回の `learn` が `PiError` で失敗 理由が表示も保存もされない 合成入力の再現では ChatGPT の Subscription Sharing の利用上限（初回の失敗も同じ原因と推定）
- 非対象：安全境界・モデル品質の評価・モデルの自動切替・API キー
- 変更可のファイル / 変更禁止のファイル：変更可 `src/ai_companion/review/pi_provider.py`・`src/ai_companion/learn.py`・`src/ai_companion/cli.py`・`src/ai_companion/store/review_jobs.py`・`README.md`・関連テスト / 変更禁止 その他
- 受け入れ条件：
  - `learn` の表示に失敗の理由（種別ごとの件数）が出る 応答本文・入力本文は出さない
  - 利用上限では その job を試行回数を増やさず queued に戻し 次の job を呼ばずに終了し 上限の解除後に再実行できる
  - 応答がない失敗はトークンを計上しない（Pi の usage がある場合はその値）
- 検証：単体テスト1〜3件と偽の `pi` を使う Mock
- 承認：初回利用の不具合を最優先で直す（2026-11-24 提示済み）

## 段階

- [x] 修正
- [x] 簡易確認
- [x] レビュー
- [x] 統合確認
- [x] 届ける

## 作業・検証の結果

- 実装：種別ごとの例外 失敗件数の表示 利用上限での job の復帰と停止（0.3.1）
- テスト：対象71件成功 全件 `./scripts/check.sh` 673件成功（2件 skip）
- レビュー：BLOCKER 0件・MAJOR 0件・MINOR 2件（実害なし）
- 未検証：修正後の実際の Pi（上限の解除後に `learn --limit 1` で確認）

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-24 | 起票 → READY → IN_PROGRESS | Manager | 初回利用の不具合 aidd_dev_junior へ委任 |
| 2026-11-24 | IN_PROGRESS → IN_REVIEW | Manager | 実装返却 対象71件成功 |
| 2026-11-24 | IN_REVIEW → DONE | Manager | 簡易レビュー BLOCKER・MAJOR 0件 全件673件成功 |

## 完了判定

受け入れ条件3つを Mock とレビューで確認 実際の Pi は未検証
