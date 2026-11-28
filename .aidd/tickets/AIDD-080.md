# AIDD-080：知識検索で関連する候補を上位から開く

- Status：IN_PROGRESS
- Type：bugfix / 重さ：normal
- Manager：Pi / Implementer：aidd_dev_mid / Reviewer：aidd_reviewer
- 目的：AIDD-066 の複数候補の順位と limit の利用動作を回帰テストで保証し、発見した不具合を修正する
- 所有範囲：`src/cos_memory/project_knowledge.py`、`tests/memory/test_project_knowledge_cli.py` のみ
- 受け入れ条件：
  1. 複数候補の順位と limit を Mock または一時DBでテストし、検索結果が期待どおりに出る
  2. 対象テスト・独立レビュー・`./check.sh` 成功
  3. commit・push・git status クリーン
- 承認：2026-11-28 オーナーがバックログ対応と push を指示

## 段階

- [ ] 再現・原因特定
- [ ] 修正
- [ ] 回帰テスト
- [ ] レビュー
- [ ] バージョン更新（対象外：別バッチで更新）
- [ ] 統合確認
- [ ] 届ける
- [ ] 動作確認

## 作業・検証の結果

未着手。

## 延期した確認

なし

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | READY → IN_PROGRESS | Manager | オーナー依頼で着手 |

## 完了判定

未完了
