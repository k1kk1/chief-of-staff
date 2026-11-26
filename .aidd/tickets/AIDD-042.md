# AIDD-042：`learn` で会話から知識ができる

- Status：DONE
- Type：feature
- 重さ：normal
- Manager：Claude Code の親セッション
- Implementer / Reviewer（別の担当）：aidd_dev_mid / aidd_reviewer
- 関連する仕様 / 依存するチケット：AIDD-027・041（実装済み） 判断ルールは SKILL.md 形式で同梱し `--system-prompt` で渡す
- 目的：コマンド1回で このプロジェクトの Codex 会話から project 知識を作り 一覧で見る
- 現状：取込・triage・job の取得・検証器・自動公開は実装済み Provider・プロンプト・候補の保存・コマンドがない
- 非対象：安全境界・モデル品質・知識の質の評価・global・merge・Skill の生成（memory だけ）・judge と review の2段呼出（v0 は1回の呼出で `learn_none` も判定）
- 変更可のファイル / 変更禁止のファイル：変更可 `src/cos_memory/review/`・`src/cos_memory/review/pipeline.py`・`src/cos_memory/config.py`・`src/cos_memory/cli.py`・新規 `src/cos_memory/learn.py`・`pyproject.toml`・`README.md`・関連テスト / 変更禁止 その他
- 受け入れ条件：
  - `learn` 1回で 取込 → triage → Pi の `gpt-6-luna` → 検証 → 公開 まで進み 公開・学習なし・失敗の件数を表示（1回の上限は既定5件）
  - 不正な応答や Pi の失敗では知識を作らず次の job へ進み 日次トークン上限で停止
  - `knowledge list` で公開中の知識と由来を表示し `learn` の応答時間・トークン・件数を `audit_metrics` に記録
- 検証：対象の単体テスト（受け入れ条件ごとに1〜3件）と偽の `pi` を使う Mock の自動 E2E 1本（合成ログ → `learn` → `knowledge list`）
- 承認：2026-11-24 オーナー「はい」（着手） モデル入力とサブスクリプション利用は AIDD-027 で承認済み

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [x] バージョン更新（0.3.0 043 とまとめて実施）
- [x] 統合確認（043 とまとめて実施 678件成功）
- [x] 届ける
- [x] 動作確認（偽の `pi` を使う自動 E2E）

## 作業・検証の結果

- 実装：`src/cos_memory/learn.py`・`review/pi_provider.py`・`review/rules/learn/SKILL.md`・`cli.py` の `learn` と `knowledge list`
- テスト：`tests.memory.test_learn tests.memory.test_cli tests.memory.test_config tests.memory.test_review_jobs tests.memory.test_review_provider` 91件成功（担当と Manager）
- レビュー：BLOCKER 0件・MAJOR 0件・MINOR 3件
- 未検証：実際の Pi・モデルの呼出（ユーザーの初回利用で確認）
- 既知の問題：Pi の自動再試行をフラグで止められない `learn` 中は書き込みロックを保持 入力超過の job を再試行 日次の境界は UTC

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-24 | 起票 → BACKLOG | Manager | 層別の旧版を利用者の操作単位へ書き直し |
| 2026-11-24 | BACKLOG → READY → IN_PROGRESS | Manager | オーナー承認 aidd_dev_mid へ委任 |
| 2026-11-24 | IN_PROGRESS → IN_REVIEW | Manager | 実装返却 対象91件成功（担当の報告） |
| 2026-11-24 | IN_REVIEW → DONE | Manager | 独立レビュー BLOCKER・MAJOR 0件 |

## 完了判定

受け入れ条件3つを対象テストとレビューで確認 実機の Pi は未検証 全件確認とバージョン更新は043とまとめて実施済み
