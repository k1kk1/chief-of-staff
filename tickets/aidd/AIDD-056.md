# AIDD-056：自動の控えで移行前の DB に戻せて Pi に API キーが渡らない

- Status：DONE
- Type：bugfix
- 重さ：normal
- Manager：Claude Code の親セッション
- Implementer / Reviewer（別の担当）：Claude Code の親セッション / aidd_reviewer
- 関連する仕様 / 依存するチケット：詳細設計 §10.7 / AIDD-043・048・052
- 目的 / 現状と期待する動作：`schedule run` と `backup` は控えの前に schema を移行する Pi だけ API キーの環境変数を渡す（README の記述と不一致）
- 非対象：作業ツリーのコードで自動実行する方式
- 変更可のファイル：`src/ai_companion/cli.py`・`review/pi_provider.py`・関連テスト・詳細設計の該当1文
- 受け入れ条件：
  - `schedule run` と `backup` の控えは移行前の schema のまま
  - Pi の子プロセスに `*_API_KEY` と `ANTHROPIC_AUTH_TOKEN` を渡さない
- 検証：対象の単体テスト 全件はバッチ後段に1回
- 承認：2026-11-25 オーナー「対応してください」（全体レビューの指摘への対応） `main` への統合は同日承認 push は未承認

## 段階

- [x] 再現・原因特定
- [x] 修正
- [x] 回帰テスト
- [x] レビュー
- [x] バージョン更新（0.9.2）
- [x] 統合確認（作業 worktree）
- [x] 届ける（`main` へ統合）
- [x] 動作確認（偽の `pi` を使う CLI のテスト）

## 作業・検証の結果

- Pi の認証は OAuth を前提とする（API キーだけで使う接続先は `learn` では使えなくなる）
- 全件661件成功（`./scripts/check.sh` 終了コード 0） 追加したテストは修正前のコードで失敗することを確認
- レビュー：BLOCKER 0件・MAJOR 0件
- 未検証：launchd からの実行・実際の Pi

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| — | — | なし | — | — | 0 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-25 | 起票 → IN_PROGRESS → IN_REVIEW | Manager | オーナー承認 実装と対象テスト |
| 2026-11-25 | IN_REVIEW → WAITING_DIRECTOR | Manager | 重大指摘0件 全件成功 統合の承認待ち |
| 2026-11-25 | WAITING_DIRECTOR → DONE | Manager | オーナー「はい」 `main` へ fast-forward 統合後の全件665件成功（未コミットの差分を含む） |

## 完了判定

受け入れ条件を対象テスト・レビューで確認 launchd からの実行と実際の Pi は未検証
