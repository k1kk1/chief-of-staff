# AIDD-082：会話木の要約失敗の理由を確認する

- Status：DONE
- Type：feature / 重さ：normal
- Manager：Pi / Implementer：aidd_dev_mid / Reviewer：aidd_reviewer
- 目的：ct build の ValueError（invalid_summary）の原因を後から区分で確認できるようにする
- 制約：応答本文・入力本文を保存しない。詳細設計と既存の再試行・日次上限を維持。本番DBの変更・モデル呼び出しは禁止
- 所有範囲：`src/cos_memory/conversation/` と `tests/memory/test_ct_*.py`（同時作業の検索担当が終了した後）。台帳・チケットは Manager のみ
- 受け入れ条件：
  1. 空・改行を含む・512バイト超・学習判定結果の形などの理由区分を `ct_work.last_error` と `ct build` の `failure_kinds` に記録し Mock 単体テストと `./check.sh` 成功
  2. 応答本文・入力本文が保存されないことをテストで確認
  3. commit・push・git status クリーン
- 承認：2026-11-28 オーナーが追加起票・実装・push を指示

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [ ] バージョン更新（対象外：同バッチの078で更新）
- [x] 統合確認
- [x] 届ける
- [x] 動作確認

## 作業・検証の結果

不正応答を4区分に分類し入力・応答本文のエラー情報への非保存をテスト。対象69件・全755件成功、独立レビュー重大指摘0件。

## 延期した確認

なし

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | READY → IN_PROGRESS | Manager | オーナー依頼で追加着手 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 対象69件成功 |
| 2026-11-28 | IN_REVIEW → DONE | Manager | 独立再レビュー重大指摘0件・全755件成功 |

## 完了判定

受け入れ条件1・2確認。push・作業ツリー状態は返却時に確認。本番での次回失敗時の区分は未検証。
