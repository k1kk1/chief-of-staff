# AIDD-050：知識の不確かな点を一覧と `start codex` で見る

- Status：DONE
- Type：feature
- 重さ：light
- Manager：Claude Code の親セッション
- Implementer / Reviewer（別の担当）：aidd_dev_junior / aidd_reviewer
- 関連する仕様 / 依存するチケット：AIDD-043・046・048
- 目的：モデルが添えた不確かな点を 人と次の Codex に伝える
- 現状：`knowledge_proposals.uncertainties` に残るが `knowledge list` と `start codex` に出ない
- 非対象：安全境界・モデル品質・知識の質の評価・手動の知識への不確かな点の追加・schema の変更
- 変更可のファイル / 変更禁止のファイル：変更可 `src/ai_companion/cli.py`・`src/ai_companion/session_start.py`・`README.md`・関連テスト / 変更禁止 その他
- 受け入れ条件：
  - `knowledge list` に公開中の版の不確かな点を表示（なければ表示しない）
  - `start codex` に渡す内容と `--print` に 不確かな点を「未確認」として知識の直後に付ける（1件の知識で最大3点・各150文字）
- 検証：対象の単体テスト（受け入れ条件ごとに1〜3件）
- 承認：2026-11-25 オーナー「q3 はい」

## 段階

- [x] 修正
- [x] 簡易確認
- [x] レビュー
- [x] 統合確認
- [x] 届ける

## 作業・検証の結果

- 実装：`knowledge list` と `start codex` に「未確認」を表示（0.7.1）
- テスト：全件627件成功 実 DB の自動の知識3件で表示を確認
- レビュー：BLOCKER 0件・MAJOR 0件・MINOR 1件（対応不要）
- 参考：`test_run_noop` は `test_session_start` の後に並べると失敗する（テスト順による import の残り 全件実行では起きない）

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-25 | 起票 → READY → IN_PROGRESS | Manager | オーナー承認 aidd_dev_junior へ委任 |
| 2026-11-25 | IN_PROGRESS → IN_REVIEW | Manager | 実装返却 |
| 2026-11-25 | IN_REVIEW → DONE | Manager | 簡易レビュー BLOCKER・MAJOR 0件 全件627件成功 |

## 完了判定

受け入れ条件2つを対象テスト・実 DB の表示・レビューで確認
