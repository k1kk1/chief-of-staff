# AIDD-042：Pi 経由の Provider

- Status：BACKLOG
- Type：feature
- 重さ：normal
- Manager：親セッション
- Implementer / Reviewer（別の担当）：aidd_dev_mid / aidd_reviewer
- 関連する仕様 / 依存するチケット：AIDD-015・027（AIDD-029 の置き換え）
- 目的 / 現状と期待する動作：Pi の非対話起動で `gpt-6-luna` を呼ぶ Provider を追加する 現状は none / fake だけ
- 非対象：安全境界の検証（`AGENTS.md` の恒久ルール）・global・merge・API キー
- 変更可のファイル / 変更禁止のファイル：変更可 `src/ai_companion/review/provider.py`・新規 `src/ai_companion/review/pi_provider.py`・`src/ai_companion/config.py`・`src/ai_companion/cli.py` の設定雛形・関連テスト・詳細設計 §2・§5.1・OD-04・AIDD-027 未決の記述がある資料・本チケット / 変更禁止 その他
- 受け入れ条件：
  - `complete(prompt) -> str` の契約で応答を返し 終了コード異常・timeout は例外にする
  - ツール・MCP・拡張・スキル探索・セッション保存なしで起動し 1回だけ呼ぶ
  - 日次トークン上限で停止し 設定未指定時は起動しない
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
