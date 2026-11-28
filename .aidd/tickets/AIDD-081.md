# AIDD-081：失敗した学習を隔離して残りを進める

- Status：DONE
- Type：bugfix / 重さ：normal
- Manager：Pi / Implementer：aidd_dev_mid / Reviewer：aidd_reviewer
- 目的：AIDD-055 の失敗 job 偏り、AIDD-042 の入力超過隔離、AIDD-043 の start 以外の `--` エラーと skill 取消理由の learn 伝達を改善する
- 依存：AIDD-078 の実装統合後に着手。078 が判断待ちの間は同一ファイルを同時編集しない
- 受け入れ条件：
  1. 失敗が先頭に複数あっても処理可能な後続 job が進み、入力超過 job は再試行せず隔離される
  2. `start` 以外の `--` 以降をエラーにし、skill 取消理由が learn に伝わる。Mock テストで確認
  3. 対象テスト・独立レビュー・`./check.sh` 成功、commit・push・git status クリーン
- 承認：2026-11-28 オーナーがバックログ対応と push を指示

## 段階

- [x] 再現・原因特定
- [x] 修正
- [x] 回帰テスト
- [x] レビュー
- [ ] バージョン更新（対象外：後続バッチで更新）
- [x] 統合確認
- [x] 届ける
- [x] 動作確認

## 作業・検証の結果

対象73件・全768件成功。失敗jobを1回の実行中に再選択せず後続を処理、入力超過は隔離。CLI区切りとskill取消理由を確認。独立再レビュー重大指摘0件。

## 延期した確認

なし

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R1 | MAJOR | rollback 後の published skill が過去の取消理由で誤って撤回済みと伝わる | 修正 | 重大指摘0件 | 1 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | BACKLOG → READY | Manager | オーナー依頼、078と所有範囲重複のため待機 |
| 2026-11-28 | READY → IN_PROGRESS | Manager | 078 の実装統合・判断待ちで着手 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 対象73件成功 |
| 2026-11-28 | IN_REVIEW → IN_PROGRESS | Manager | R1 修正依頼 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | R1 修正・対象73件成功 |
| 2026-11-28 | IN_REVIEW → DONE | Manager | 独立再レビュー重大指摘0件・全768件成功 |

## 完了判定

受け入れ条件1・2確認。push と作業ツリー状態は完了返却時に確認。本番の次回定期実行は未検証。
