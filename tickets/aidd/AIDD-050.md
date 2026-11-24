# AIDD-050：知識の不確かな点を一覧と `start codex` で見る

- Status：IN_PROGRESS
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

- [ ] 修正
- [ ] 簡易確認
- [ ] レビュー
- [ ] 統合確認
- [ ] 届ける

## 作業・検証の結果

未着手

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-25 | 起票 → READY → IN_PROGRESS | Manager | オーナー承認 aidd_dev_junior へ委任 |

## 完了判定

未完了
