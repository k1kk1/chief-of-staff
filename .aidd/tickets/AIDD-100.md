# AIDD-100：Apple FM の学習結果の検証失敗を把握する

- Status：IN_REVIEW
- Type：bugfix / 重さ：normal
- Manager：Pi / Implementer：aidd_dev_mid / Reviewer：aidd_reviewer
- 依存：AIDD-095
- 目的：複製DBの1件が validation 拒否された原因を、合成入力と既存コードから切り分け、形式上の不整合があれば修正する。モデル品質の評価は行わない。
- 非対象：本番 learn・本番DB・実ログ・実応答内容の読取、FM再試行、課金、モデル品質評価。
- 変更可：`src/cos_memory/review/apple_fm_provider.py` とその専用テスト・schema fixture。台帳・チケットはManagerのみ。
- 受け入れ条件：
  1. 合成の有効な learn_none・memory・skill の応答を既存 validator に渡せるかテストする。
  2. コードや形式の不整合を発見した場合は修正し、対象テストが成功する。発見できなければ未解明と記録する。
  3. 独立レビュー後、全件確認を実施しコミットする。
- 検証：対象 unittest、バッチ後段 `./check.sh`。
- 承認：2026-11-28 ユーザーが残課題対応を指示。実FMや本番変更は含まない。

## 段階

- [x] 再現・原因特定（合成データでは再現せず、実際の拒否原因は未解明）
- [ ] 修正（対象外：合成テストで不整合なし）
- [x] 回帰テスト
- [ ] レビュー
- [ ] バージョン更新
- [ ] 統合確認
- [ ] 届ける
- [ ] 動作確認

## 作業・検証の結果

合成 learn_none・memory・skill 応答はいずれも provider Mock 経由で既存 validator を通過。対象2件成功（担当報告）。複製DBでの実応答の拒否原因は未解明。

## 延期した確認

実FM・複製DB再試行はしない。品質の評価は実運用フィードバックで扱う。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | BACKLOG → READY → IN_PROGRESS | Manager | ユーザー指示・作業担当へ委任 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 合成3種が validator を通過、原因未解明 |

## 完了判定

未完了。
