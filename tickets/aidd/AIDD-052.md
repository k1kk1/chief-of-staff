# AIDD-052：毎朝 自動で `learn` が動く

- Status：DONE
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
- [x] 実装
- [x] テスト
- [x] レビュー
- [x] バージョン更新（0.9.0）
- [x] 統合確認
- [x] 届ける
- [x] 動作確認（偽の `launchctl`・`pi` を使う自動 E2E）

## 作業・検証の結果

- 実装：`schedule install / uninstall / status / run` Pi の既定 effort を medium
- テスト：全件650件成功
- レビュー：1周目 MAJOR 1件 → 修正 → 2周目 BLOCKER・MAJOR 0件
- 未検証：launchd からの実際の実行・スリープ復帰後の動作・launchd が開いているログの切り詰め
- 既知の問題：作業ツリーのコードで動くため 開発途中の状態だと朝の実行が失敗し得る

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R1 | MAJOR | 再登録の失敗で旧ジョブが launchd から消えたままになる | 復元後に旧 plist を登録し直す bootstrap の再試行 | 解消 | 1 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-25 | 起票 → READY → IN_PROGRESS | Manager | オーナー承認 aidd_dev_mid へ委任 |
| 2026-11-25 | IN_PROGRESS → IN_REVIEW | Manager | 実装返却 |
| 2026-11-25 | IN_REVIEW → IN_PROGRESS | Manager | 全件647件成功 MAJOR 1件 修正1周目 |
| 2026-11-25 | IN_PROGRESS → IN_REVIEW → DONE | Manager | 再レビュー重大指摘0件 全件650件成功 |

## 完了判定

受け入れ条件3つを対象テスト・自動 E2E・レビューで確認 launchd からの実行は未検証
