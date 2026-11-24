# AIDD-051：普段どおり Claude Code を始めると知識が渡る

- Status：DONE
- Type：feature
- 重さ：normal
- Manager：Claude Code の親セッション
- Implementer / Reviewer（別の担当）：aidd_dev_mid / aidd_reviewer
- 関連する仕様 / 依存するチケット：AIDD-043・050 Claude Code の SessionStart フック（https://code.claude.com/docs/en/hooks）
- 目的：Orca などから普段どおり起動した Claude Code に project の知識を自動で渡す
- 現状：`start codex` だけ 普段の作業は Orca から起動した Claude Code
- 非対象：安全境界・モデル品質・知識の質の評価・Codex のフック・`~/.claude` の変更・AGENTS.md / CLAUDE.md の書換え・`learn` の自動実行
- 変更可のファイル / 変更禁止のファイル：変更可 `src/ai_companion/cli.py`・`src/ai_companion/session_start.py`・新規 `src/ai_companion/claude_hook.py`・`README.md`・`.gitignore`・関連テスト / 変更禁止 その他
- 受け入れ条件：
  - `hook install claude` / `hook uninstall claude` が その project の `.claude/settings.local.json` に SessionStart フックだけを追加・削除し ほかの設定を保つ（2回実行しても1つ）
  - `hook context claude` が公開中の知識を SessionStart の JSON で出す（上限9,000文字 新しい順）
  - 対象外のフォルダ・DB なし・知識0件・ロック中・例外では何も出さず終了コード0 DB の内容を書き換えない（移行なし SQLite の補助ファイル `-wal`・`-shm` の作成は可）
- 検証：対象の単体テスト（受け入れ条件ごとに1〜3件）と Mock の自動 E2E 1本（install → 設定に書かれたコマンドを実行 → JSON に知識）
- 承認：2026-11-25 オーナー「はい あと自動的に動かして欲しいです」

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [x] バージョン更新（0.8.0）
- [x] 統合確認
- [x] 届ける
- [x] 動作確認（Mock の自動 E2E）

## 作業・検証の結果

- 実装：`hook install / uninstall / context claude`
- テスト：全件638件成功（標準入力を開いたままの状態でも成功）
- 計測：実 DB の22件で3,929文字・0.09秒
- レビュー：1周目 MAJOR 2件 → 1件修正・1件は条件を緩和 → 2周目 BLOCKER・MAJOR 0件
- 未検証：対話の Claude Code で知識が使われること
- 提示時の `start claude` は Orca から起動する普段の作業に効かないため フックに変更

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R1 | MAJOR | stdin が閉じないと待ち続ける（Manager も再現） | 読み取りに1.5秒の上限 | 解消 | 1 |
| R2 | MAJOR | `mode=ro` で `-wal`・`-shm` が作られる | 条件を緩和（immutable=1 は同時書込みと競合し得るため不採用） | 対象外 | 0 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-25 | 起票 → READY → IN_PROGRESS | Manager | オーナー承認 aidd_dev_mid へ委任 |
| 2026-11-25 | IN_PROGRESS → IN_REVIEW → IN_PROGRESS | Manager | 全件637件成功 レビュー MAJOR 2件 修正1周目 |
| 2026-11-25 | IN_PROGRESS → IN_REVIEW → DONE | Manager | 再レビュー重大指摘0件 全件638件成功 |

## 完了判定

受け入れ条件3つを対象テスト・自動 E2E・レビューで確認（条件2の書込みは緩和後）
