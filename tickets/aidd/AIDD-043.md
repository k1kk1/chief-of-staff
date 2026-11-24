# AIDD-043：知識付きで Codex を始め 誤りを取り消せる

- Status：IN_PROGRESS
- Type：feature
- 重さ：normal
- Manager：Claude Code の親セッション
- Implementer / Reviewer（別の担当）：aidd_dev_mid / aidd_reviewer
- 関連する仕様 / 依存するチケット：AIDD-040（実装済み）・042（`cli.py` を共有するため 042 の後）
- 目的：公開中の知識を渡して Codex を開始し 誤った知識を理由付きで取り消して次の学習へ反映する
- 現状：知識の書き出しと取り消しは内部関数と手動スクリプトだけ
- 非対象：安全境界・モデル品質・知識の質の評価・global・Claude Code・既存の AGENTS.md / CLAUDE.md / `~/.codex` の書換え・自動起動
- 変更可のファイル / 変更禁止のファイル：変更可 `src/ai_companion/cli.py`・`src/ai_companion/learn.py`・新規 `src/ai_companion/session_start.py`・`scripts/project_knowledge_context.py`・`scripts/project_knowledge_session.py`・`README.md`・関連テスト / 変更禁止 その他
- 受け入れ条件：
  - `start codex` で 公開中の project 知識を渡して Codex が起動（知識0件でも起動 `--print` で渡す内容を表示）
  - `knowledge revoke <id> --reason <理由>` で取り消すと 次の `start codex` に含まれず 理由が次の `learn` のプロンプトに入る
  - DB のコピーを作る `backup` を提供
- 検証：対象の単体テスト（受け入れ条件ごとに1〜3件）と偽の `pi`・`codex` を使う Mock の自動 E2E 1本（`learn` → `start codex` → `revoke` → `learn`）
- 承認：2026-11-24 オーナー「はい」（着手） モデル入力とサブスクリプション利用は AIDD-027 で承認済み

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
| 2026-11-24 | 起票 → BACKLOG | Manager | 層別の旧版を利用者の操作単位へ書き直し |
| 2026-11-24 | BACKLOG → READY | Manager | オーナー承認 042 の完了後に着手 |
| 2026-11-24 | READY → IN_PROGRESS | Manager | 042 完了 aidd_dev_mid へ委任 |

## 完了判定

未完了
