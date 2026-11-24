# AIDD-051：普段どおり Claude Code を始めると知識が渡る

- Status：IN_PROGRESS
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
  - 対象外のフォルダ・DB なし・知識0件・ロック中・例外では何も出さず終了コード0 DB の移行や書込みをしない
- 検証：対象の単体テスト（受け入れ条件ごとに1〜3件）と Mock の自動 E2E 1本（install → 設定に書かれたコマンドを実行 → JSON に知識）
- 承認：2026-11-25 オーナー「はい あと自動的に動かして欲しいです」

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

- 提示時の `start claude` は Orca から起動する普段の作業に効かないため フックに変更

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-25 | 起票 → READY → IN_PROGRESS | Manager | オーナー承認 aidd_dev_mid へ委任 |

## 完了判定

未完了
