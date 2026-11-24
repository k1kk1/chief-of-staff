# AIDD-052：毎朝 自動で `learn` が動く

- Status：IN_PROGRESS
- Type：feature
- 重さ：normal
- Manager：Claude Code の親セッション
- Implementer / Reviewer（別の担当）：aidd_dev_mid / aidd_reviewer
- 関連する仕様 / 依存するチケット：AIDD-042・043・045・048
- 目的：操作なしで毎日学習し 状況を確認・停止できる
- 現状：`learn` は手動だけ luna の既定 effort は low（調査で low は5件中0件 medium は2件）
- 非対象：安全境界・モデル品質・知識の質の評価・通知・macOS 以外・Mac の外への控え・実行役の自動切替
- 変更可のファイル / 変更禁止のファイル：変更可 `src/ai_companion/cli.py`・`src/ai_companion/providers.py`・`src/ai_companion/config.py`・新規 `src/ai_companion/schedule.py`・`README.md`・関連テスト / 変更禁止 その他
- 受け入れ条件：
  - `schedule install [--hour 7 --minute 0 --limit 10]` が launchd に登録し `schedule uninstall` で外せる（再実行で1つだけ・ほかの LaunchAgent に触れない）
  - 自動実行は `learn` の前に DB の控えを作り自動の控えを新しい7個だけ残す 利用上限・予算・失敗では次回に続きから再開する
  - `schedule status` に登録の有無・時刻・前回の結果（日時・公開・学習なし・失敗・重複・トークン）を表示 Pi の既定 effort は medium
- 検証：対象の単体テスト（受け入れ条件ごとに1〜3件）と 偽の `launchctl`・`pi` を使う Mock の自動 E2E 1本
- 承認：2026-11-25 オーナー「自動的に動かして欲しいです」「おまかせします」（Pi の luna・medium・10件・朝7時）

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

未着手

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-25 | 起票 → READY → IN_PROGRESS | Manager | オーナー承認 aidd_dev_mid へ委任 |

## 完了判定

未完了
