# AIDD-130：学習待ちと学習なしを区別して見る

- Status：DONE / Type：bugfix / 重さ：light
- 目的：要約待ちの候補を `no_learn` と誤表示せず、実際に処理された件数を確認する。
- 受け入れ条件：
  1. 合成fold待ちは `no_learn`・`processed` を増やさず、waiting状態を報告する。
  2. 実際のno_learn応答と公開・失敗・日次上限の集計を維持する。
- 根拠：複製learnでprocessed 1・no_learn 5と出力され、待機中の候補までno_learnへ加算していた。
- 制約：実HOME・DB・ログ・設定・launchd・モデル・ネットワーク禁止。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-30 | 起票 → IN_PROGRESS | Manager | 複製learnの集計誤りを確認 |
| 2026-11-30 | IN_PROGRESS → DONE | Manager | 独立レビュー重大指摘なし、main全1318件成功 |
