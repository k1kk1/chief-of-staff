# AIDD-079：会話木の要約を失敗時にも続ける

- Status：IN_PROGRESS
- Type：bugfix / 重さ：normal
- Manager：Pi / Implementer：aidd_dev_mid / Reviewer：aidd_reviewer
- 目的：AIDD-077 本番 ct build の ValueError の原因を特定し、動作不良なら修正する
- 制約：本番DB変更禁止、実ログ確認は指示範囲だけ、従量課金禁止
- 所有範囲：`src/cos_memory/conversation/` と `tests/memory/test_ct_*.py`。ただし `conversation/search.py`・`test_ct_search.py` は080担当、それ以外は変更しない
- 受け入れ条件：
  1. 該当失敗の原因を確認し、修正可能なら Mock 回帰テストで再発を防ぐ。想定済み不正応答なら証拠と理由を記録する
  2. 対象テスト・独立レビュー・`./check.sh` 成功
  3. commit・push・git status クリーン
- 承認：2026-11-28 オーナーが起票・修正と push を指示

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
