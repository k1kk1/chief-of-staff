# AIDD-043：会話から知識までの実行経路

- Status：BACKLOG
- Type：feature
- 重さ：normal
- Manager：親セッション
- Implementer / Reviewer（別の担当）：aidd_dev_mid / aidd_reviewer
- 関連する仕様 / 依存するチケット：AIDD-041・042
- 目的 / 現状と期待する動作：judge・review のルール（SKILL.md 形式）と AIDD-041 の検証器を process_next_review・保存・公開へ接続し 1コマンドで動かす
- 非対象：安全境界の検証（`AGENTS.md` の恒久ルール）・global・merge・Skill の更新（memory だけを公開）
- 変更可のファイル / 変更禁止のファイル：変更可 `src/ai_companion/orchestrator.py`・`src/ai_companion/review/`（`provider.py`・`pi_provider.py` を除く）・`src/ai_companion/store/review_jobs.py`・`src/ai_companion/cli.py`・新規 `src/ai_companion/review/rules/`・`pyproject.toml`・関連テスト・本チケット / 変更禁止 その他
- 受け入れ条件：
  - `learn` コマンド1回で 取込 → triage → judge → review → 検証 → 保存 → project 公開まで進む
  - 検証に失敗した応答は公開せず隔離し 次のジョブを続ける
  - fake Provider の Mock テストで公開・学習なし・不正応答を確認
- 検証コマンド / 想定する結果 / 証拠の保存先：対象の単体・Mock テスト / 成功 / 本チケット
- ユーザー承認が必要な判断 / 既存の承認：着手の承認待ち モデル入力とサブスクリプション利用は AIDD-027 で承認済み

## 段階

- [ ] 計画
- [ ] 実装
- [ ] テスト
- [ ] レビュー
- [ ] バージョン更新
- [ ] 統合確認
- [ ] 届ける
- [ ] 動作確認

## 作業・検証の結果

未着手

## 延期した確認

なし

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-24 | 起票 → BACKLOG | Manager | v0 の縦断 着手の承認待ち |

## 完了判定

未完了
